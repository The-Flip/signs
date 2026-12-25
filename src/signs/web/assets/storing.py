"""Keeping, replacing, deleting and copying out asset files."""

import hashlib
import logging
import shutil
import uuid
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from time import monotonic

from botocore.exceptions import BotoCoreError, ClientError
from django.core.files import File
from django.core.files.storage import default_storage
from django.db import connection, transaction
from django.utils import timezone
from s3transfer.exceptions import RetriesExceededError

from signs.web.accounts.models import User
from signs.web.assets.models import Asset, folder_of, path_problem

logger = logging.getLogger(__name__)

# Held while a new path is checked and added, so two uploads can't each find
# no clash and both add, say, `a` and `a/b`. Any fixed number serves.
NEW_PATH_LOCK = 7_465_839

MAX_UPLOAD_MB = 50
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
# A stored name keeps a short extension, so storage and downloads know the type,
# and drops a long one, so the name always fits its column.
MAX_STORED_SUFFIX = 10


# What storage raises when it can't do as asked: OSError on disk, which is also
# what the bucket raises for a missing file, botocore's own for anything else the
# bucket refuses or can't be reached for, and s3transfer's when a download keeps
# failing partway.
STORAGE_ERRORS = (OSError, BotoCoreError, ClientError, RetriesExceededError)

# How long copying a template's folder out of storage may take before rendering
# starts. With the render's own limit and one slow last file, it fits inside
# Gunicorn's timeout in the Dockerfile, so a slow bucket gets an error page.
COPY_BUDGET_SECONDS = 30


class AssetError(Exception):
    """A file that can't be kept or read as asked, with a reason to show the person."""


def check_upload(path: str, size: int) -> None:
    """Raise AssetError if a file of this size can't be kept at this path."""
    problem = path_problem(path)
    if problem:
        raise AssetError(f"{path}: {problem}")
    if size > MAX_UPLOAD_BYTES:
        raise AssetError(f"{path} is bigger than {MAX_UPLOAD_MB} MB")


def check_no_clash(path: str) -> None:
    """Raise AssetError if a file and a folder would share this name.

    `a` and `a/b` can't both exist: a folder copied out for rendering couldn't hold both.
    """
    ancestors = [str(folder) for folder in PurePosixPath(path).parents if str(folder) != "."]
    if Asset.objects.filter(path__in=ancestors).exists():
        raise AssetError(f"{path}: a file already has the name of one of its folders")
    if under(path):
        raise AssetError(f"{path}: a folder already has that name")


def checksum(file: File[bytes]) -> str:
    digest = hashlib.sha256()
    for chunk in file.chunks():
        digest.update(chunk)
    file.seek(0)
    return digest.hexdigest()


def stored_name(path: str) -> str:
    """A name no other upload has, so bytes are never shared or overwritten."""
    suffix = PurePosixPath(path).suffix.lower()
    kept = suffix if len(suffix) <= MAX_STORED_SUFFIX else ""
    return f"assets/{uuid.uuid4().hex}{kept}"


@transaction.atomic
def save_asset(path: str, file: File[bytes], *, uploaded_by: User | None) -> Asset:
    """Keep a file at this path, replacing whatever was there.

    Each upload's bytes are its own, so deleting or replacing one file can't take
    bytes another still uses. If the database work fails, the new bytes are left
    unused in storage, which costs space but loses nothing.
    """
    # The form checks too; this keeps every caller, such as a shell, as careful.
    check_upload(path, file.size or 0)
    previous = Asset.objects.select_for_update().filter(path=path).first()
    if previous is None:
        lock_new_paths()
        check_no_clash(path)
    sha256 = checksum(file)
    name = default_storage.save(stored_name(path), file)
    asset, _ = Asset.objects.update_or_create(
        path=path,
        defaults={
            "file": name,
            "size": file.size or 0,
            "sha256": sha256,
            "uploaded_by": uploaded_by,
            "uploaded_at": timezone.now(),
        },
    )
    if previous is not None:
        discard_on_commit(previous.stored_name)
    return asset


def lock_new_paths() -> None:
    """Wait for any other upload adding a path, until this transaction ends.

    SQLite, in development, already lets only one transaction write at a time.
    """
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [NEW_PATH_LOCK])


def save_assets(
    uploads: Iterable[tuple[str, File[bytes]]], *, uploaded_by: User | None
) -> list[Asset]:
    """Keep several files, or none of them, and none of their bytes, if any can't be kept."""
    saved: list[Asset] = []
    try:
        with transaction.atomic():
            for path, file in uploads:
                saved.append(save_asset(path, file, uploaded_by=uploaded_by))
    except Exception:
        for asset in saved:
            discard(asset.stored_name)
        raise
    return saved


@transaction.atomic
def delete_asset(path: str) -> None:
    """Delete the file at this path, raising Asset.DoesNotExist if there's none."""
    asset = Asset.objects.select_for_update().get(path=path)
    asset.delete()
    discard_on_commit(asset.stored_name)


def discard_on_commit(name: str) -> None:
    """Delete these bytes once nothing can roll back to needing them."""
    transaction.on_commit(lambda: discard(name))


def discard(name: str) -> None:
    """Delete bytes nothing uses. A failure only leaves them unused, so it's logged."""
    try:
        default_storage.delete(name)
    except STORAGE_ERRORS:
        logger.exception("Could not delete unused bytes %s", name)


def under(path: str) -> list[Asset]:
    """The files inside the folder named `path`, matched by exact case on any database."""
    prefix = f"{path}/"
    return [a for a in Asset.objects.filter(path__startswith=prefix) if a.path.startswith(prefix)]


def copy_with_folder(path: str, dest: Path) -> Path:
    """Copy the file at `path`, and everything in its folder and below, into `dest`.

    A template links its images by paths relative to itself, so they must sit
    around it as they did when it was uploaded. A file at the top has the whole
    store as its folder, so keep templates in folders of their own. Returns where
    the file itself went. Raises AssetError once copying has taken longer than
    COPY_BUDGET_SECONDS.
    """
    folder = folder_of(path)
    deadline = monotonic() + COPY_BUDGET_SECONDS
    for asset in under(folder) if folder else Asset.objects.all():
        relative = PurePosixPath(asset.path).relative_to(folder) if folder else asset.path
        target = (dest / relative).resolve()
        if not target.is_relative_to(dest.resolve()):
            raise AssetError(f"{asset.path} would be copied outside its folder")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with default_storage.open(asset.stored_name, "rb") as source, target.open("wb") as copy:
                shutil.copyfileobj(source, copy)
        except STORAGE_ERRORS as error:
            raise AssetError(f"Couldn't read {asset.path} from storage: {error}") from error
        # After each file, the last included, so rendering starts only within budget.
        if monotonic() > deadline:
            raise AssetError(
                f"Copying {path}'s folder from storage took over {COPY_BUDGET_SECONDS} seconds"
            )
    return dest / PurePosixPath(path).name
