"""Keeping, replacing, deleting and copying out asset files."""

import hashlib
import shutil
from pathlib import Path, PurePosixPath

from django.core.files import File
from django.core.files.storage import default_storage
from django.db import transaction

from signs.web.accounts.models import User
from signs.web.assets.models import Asset, path_problem

MAX_UPLOAD_BYTES = 50 * 1024 * 1024


class AssetError(Exception):
    """A file that can't be kept as asked, with a reason to show the person."""


def check_upload(path: str, size: int) -> None:
    """Raise AssetError if a file of this size can't be kept at this path."""
    problem = path_problem(path)
    if problem:
        raise AssetError(f"{path}: {problem}")
    if size > MAX_UPLOAD_BYTES:
        raise AssetError(f"{path} is bigger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")


def checksum(file: File[bytes]) -> str:
    digest = hashlib.sha256()
    for chunk in file.chunks():
        digest.update(chunk)
    file.seek(0)
    return digest.hexdigest()


@transaction.atomic
def save_asset(path: str, file: File[bytes], *, uploaded_by: User | None) -> Asset:
    """Keep a file at this path, replacing whatever was there."""
    check_upload(path, file.size or 0)
    sha256 = checksum(file)
    name = f"assets/{sha256}{PurePosixPath(path).suffix.lower()}"
    if not default_storage.exists(name):
        # If the database work below fails, these bytes stay unreferenced; a later
        # upload of the same content reuses them.
        name = default_storage.save(name, file)
    previous = Asset.objects.select_for_update().filter(path=path).first()
    replaced = previous.stored_name if previous else None
    asset, _ = Asset.objects.update_or_create(
        path=path,
        defaults={
            "file": name,
            "size": file.size or 0,
            "sha256": sha256,
            "uploaded_by": uploaded_by,
        },
    )
    if replaced and replaced != name:
        transaction.on_commit(lambda: discard_if_unused(replaced))
    return asset


@transaction.atomic
def delete_asset(path: str) -> None:
    """Delete the file at this path, and its bytes once no path uses them."""
    asset = Asset.objects.select_for_update().get(path=path)
    name = asset.stored_name
    asset.delete()
    transaction.on_commit(lambda: discard_if_unused(name))


def discard_if_unused(name: str) -> None:
    if not Asset.objects.filter(file=name).exists():
        default_storage.delete(name)


def copy_with_folder(path: str, dest: Path) -> Path:
    """Copy the file at `path`, and everything in its folder and below, into `dest`.

    A template links its images by paths relative to itself, so they must sit
    around it as they did when it was uploaded. Returns where the file itself went.
    """
    folder = Asset(path=path).folder
    inside = Asset.objects.filter(path__startswith=f"{folder}/") if folder else Asset.objects
    for asset in inside.all():
        relative = PurePosixPath(asset.path).relative_to(folder) if folder else asset.path
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with default_storage.open(asset.stored_name, "rb") as source, target.open("wb") as copy:
            shutil.copyfileobj(source, copy)
    return dest / PurePosixPath(path).name
