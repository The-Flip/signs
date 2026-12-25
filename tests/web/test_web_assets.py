import hashlib
import io
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError, ReadTimeoutError
from django.core.files import File
from django.core.files.base import ContentFile
from django.core.files.storage import InMemoryStorage, default_storage
from django.test import Client
from pytest_django.fixtures import DjangoCaptureOnCommitCallbacks
from s3transfer.exceptions import RetriesExceededError

from signs.web.accounts.models import User
from signs.web.assets import storing, views
from signs.web.assets.models import Asset, path_problem
from signs.web.assets.storing import (
    AssetError,
    copy_with_folder,
    delete_asset,
    save_asset,
    save_assets,
)
from signs.web.routing import Capability

SignIn = Callable[..., User]

pytestmark = pytest.mark.django_db


@pytest.fixture
def manager(sign_in: SignIn) -> User:
    return sign_in(Capability.MANAGE_ASSETS)


def stored(path: str, content: bytes = b"logo") -> Asset:
    return save_asset(path, ContentFile(content, name=Path(path).name), uploaded_by=None)


def read(asset: Asset) -> bytes:
    with default_storage.open(asset.stored_name) as file:
        data: bytes = file.read()
    return data


# ---- Paths ----


@pytest.mark.parametrize(
    "path", ["logo.png", "machine-signs/template 2026.sla", "a/b/c_d.PNG", "x" * 200]
)
def test_ordinary_paths_are_fine(path: str) -> None:
    assert path_problem(path) is None


@pytest.mark.parametrize(
    "path",
    ["", "/logo.png", "../logo.png", "a/../b.png", "a//b.png", "a/.hidden", "a/b/", "x" * 256],
)
def test_paths_that_could_escape_or_confuse_are_refused(path: str) -> None:
    assert path_problem(path) is not None


# ---- Storing ----


def test_an_upload_is_kept_with_who_sent_it_and_its_checksum(sign_in: SignIn) -> None:
    uploader = sign_in(Capability.MANAGE_ASSETS)
    asset = save_asset(
        "machine-signs/logo.png", ContentFile(b"logo", name="logo.png"), uploaded_by=uploader
    )
    assert (asset.folder, asset.name, asset.size) == ("machine-signs", "logo.png", 4)
    assert asset.sha256 == hashlib.sha256(b"logo").hexdigest()
    assert asset.uploaded_by == uploader
    assert read(asset) == b"logo"


def test_replacing_a_file_keeps_its_path_and_drops_the_old_content(
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    old = stored("logo.png", b"old").stored_name
    with django_capture_on_commit_callbacks(execute=True):
        new = stored("logo.png", b"new")
    assert Asset.objects.count() == 1
    assert read(new) == b"new"
    assert not default_storage.exists(old)


def test_files_with_the_same_content_keep_their_own_bytes(
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    first = stored("a/logo.png")
    second = stored("b/logo.png")
    assert first.stored_name != second.stored_name
    assert first.sha256 == second.sha256
    with django_capture_on_commit_callbacks(execute=True):
        delete_asset("a/logo.png")
    assert read(Asset.objects.get()) == b"logo"


def test_a_long_extension_still_fits_its_stored_name() -> None:
    asset = stored(f"logo.{'x' * 200}")
    column = Asset._meta.get_field("file").max_length
    assert column is not None
    assert len(asset.stored_name) <= column
    assert read(asset) == b"logo"


@pytest.mark.parametrize(("first", "second"), [("a", "a/b.png"), ("a/b.png", "a")])
def test_a_file_and_a_folder_cannot_share_a_name(first: str, second: str) -> None:
    stored(first)
    with pytest.raises(AssetError, match="name"):
        stored(second)
    assert [asset.path for asset in Asset.objects.all()] == [first]


def test_several_uploads_are_kept_together_or_not_at_all() -> None:
    stored("a")
    uploads = [("one.png", ContentFile(b"1", name="one.png")), ("a/two.png", ContentFile(b"2"))]
    with pytest.raises(AssetError):
        save_assets(uploads, uploaded_by=None)
    assert [asset.path for asset in Asset.objects.all()] == ["a"]


def test_deleting_a_file_removes_its_bytes(
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    name = stored("logo.png").stored_name
    with django_capture_on_commit_callbacks(execute=True):
        delete_asset("logo.png")
    assert not Asset.objects.exists()
    assert not default_storage.exists(name)


def test_an_upload_too_big_or_badly_named_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(storing, "MAX_UPLOAD_BYTES", 3)
    with pytest.raises(AssetError, match="bigger"):
        stored("logo.png", b"logo")
    with pytest.raises(AssetError, match="letters"):
        stored("../logo.png")
    assert not Asset.objects.exists()


def test_replacing_a_file_records_the_new_upload(sign_in: SignIn) -> None:
    first = stored("logo.png", b"old")
    Asset.objects.filter(pk=first.pk).update(uploaded_at=first.uploaded_at - timedelta(days=3))
    uploader = sign_in(Capability.MANAGE_ASSETS)
    replaced = save_asset("logo.png", ContentFile(b"new", name="logo.png"), uploaded_by=uploader)
    assert replaced.uploaded_by == uploader
    assert replaced.uploaded_at > first.uploaded_at


def test_a_refused_batch_leaves_no_bytes_behind() -> None:
    stored("b/c.png")
    kept = set(default_storage.listdir("assets")[1])
    uploads = [("one.png", ContentFile(b"1", name="one.png")), ("b", ContentFile(b"2", name="b"))]
    with pytest.raises(AssetError):
        save_assets(uploads, uploaded_by=None)
    assert set(default_storage.listdir("assets")[1]) == kept


def test_bytes_that_will_not_delete_do_not_undo_a_delete(
    monkeypatch: pytest.MonkeyPatch,
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    stored("logo.png")

    class Refusing(InMemoryStorage):
        def delete(self, name: str) -> None:
            raise OSError("storage is down")

    monkeypatch.setattr(storing, "default_storage", Refusing())
    with django_capture_on_commit_callbacks(execute=True):
        delete_asset("logo.png")
    assert not Asset.objects.exists()


def test_a_file_and_folder_that_slipped_in_together_are_reported(tmp_path: Path) -> None:
    # Only a race between two uploads gets here; save_asset refuses it otherwise.
    stored("kit/sign.sla")
    stored("kit/a")
    Asset.objects.create(path="kit/a/b.png", file=stored("x.png").stored_name, size=4, sha256="")
    with pytest.raises(AssetError):
        copy_with_folder("kit/sign.sla", tmp_path)


def test_a_template_is_copied_out_with_everything_beside_and_below_it(tmp_path: Path) -> None:
    stored("machine-signs/sign.sla", b"<sla/>")
    stored("machine-signs/images/logo.png")
    stored("other/sign.sla", b"other")
    stored("Machine-signs/stray.png")
    template = copy_with_folder("machine-signs/sign.sla", tmp_path)
    assert template == tmp_path / "sign.sla"
    assert template.read_bytes() == b"<sla/>"
    assert (tmp_path / "images" / "logo.png").read_bytes() == b"logo"
    assert sorted(p.name for p in tmp_path.rglob("*")) == ["images", "logo.png", "sign.sla"]


# ---- Pages ----


def test_a_file_missing_from_storage_is_reported(tmp_path: Path) -> None:
    default_storage.delete(stored("machine-signs/sign.sla").stored_name)
    with pytest.raises(AssetError, match="Couldn't read machine-signs/sign.sla"):
        copy_with_folder("machine-signs/sign.sla", tmp_path)


def test_files_need_the_manage_assets_capability(client: Client, sign_in: SignIn) -> None:
    sign_in(Capability.EDIT_SIGNS)
    stored("logo.png")
    assert client.get("/assets/").status_code == 403
    assert client.get("/assets/files/logo.png").status_code == 403
    assert client.post("/assets/upload/").status_code == 403
    assert client.post("/assets/delete/", {"path": "logo.png"}).status_code == 403
    assert Asset.objects.exists()


def test_the_list_shows_each_file_by_folder(client: Client, manager: User) -> None:
    stored("machine-signs/sign.sla")
    stored("logo.png")
    page = client.get("/assets/").content.decode()
    assert "machine-signs" in page
    assert "sign.sla" in page
    assert "logo.png" in page


def test_several_files_can_be_uploaded_into_a_folder(client: Client, manager: User) -> None:
    files = [ContentFile(b"one", name="one.png"), ContentFile(b"two", name="two.sla")]
    response = client.post("/assets/upload/", {"folder": "/machine-signs/", "file": files})
    assert response.status_code == 302
    assert [(a.path, a.uploaded_by) for a in Asset.objects.all()] == [
        ("machine-signs/one.png", manager),
        ("machine-signs/two.sla", manager),
    ]


def test_an_upload_that_would_not_store_is_refused_with_the_reason(
    client: Client, manager: User
) -> None:
    response = client.post(
        "/assets/upload/", {"folder": "a/../b", "file": [ContentFile(b"x", name="x.png")]}
    )
    assert response.status_code == 400
    assert "letters" in response.content.decode()
    assert not Asset.objects.exists()


def test_an_upload_that_clashes_with_a_file_is_refused_and_keeps_nothing(
    client: Client, manager: User
) -> None:
    stored("a")
    files = [ContentFile(b"1", name="one.png"), ContentFile(b"2", name="two.png")]
    response = client.post("/assets/upload/", {"folder": "a", "file": files})
    assert response.status_code == 400
    assert "name of one of its folders" in response.content.decode()
    assert [asset.path for asset in Asset.objects.all()] == ["a"]


def test_an_upload_with_no_file_is_refused(client: Client, manager: User) -> None:
    response = client.post("/assets/upload/", {"folder": "machine-signs"})
    assert response.status_code == 400
    assert "required" in response.content.decode()


def test_uploading_a_file_again_through_the_page_replaces_it(client: Client, manager: User) -> None:
    stored("logo.png", b"old")
    client.post("/assets/upload/", {"folder": "", "file": [ContentFile(b"new", name="logo.png")]})
    assert read(Asset.objects.get()) == b"new"


def test_a_file_downloads_under_its_own_name(client: Client, manager: User) -> None:
    stored("machine-signs/logo.png")
    response = client.get("/assets/files/machine-signs/logo.png")
    assert response.status_code == 200
    assert response.getvalue() == b"logo"
    assert response["Content-Disposition"] == 'attachment; filename="logo.png"'
    assert client.get("/assets/files/machine-signs/missing.png").status_code == 404


class UnreachableStorage(InMemoryStorage):
    """A bucket that's down: every request fails as botocore fails it."""

    def _open(self, name: str, mode: str = "rb") -> File[bytes]:
        raise EndpointConnectionError(endpoint_url="https://storage.example.org")

    def delete(self, name: str) -> None:
        raise ClientError({"Error": {"Code": "503", "Message": "Slow Down"}}, "DeleteObject")


@pytest.fixture
def unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    use_storage(monkeypatch, UnreachableStorage())


def test_a_download_when_storage_is_down_says_so(
    client: Client, manager: User, unreachable: None, caplog: pytest.LogCaptureFixture
) -> None:
    Asset.objects.create(path="logo.png", file="assets/logo.png", size=4, sha256="")
    response = client.get("/assets/files/logo.png")
    assert response.status_code == 503
    assert "Couldn't read logo.png" in caplog.text


def test_copying_out_when_storage_is_down_is_reported(tmp_path: Path, unreachable: None) -> None:
    Asset.objects.create(path="kit/sign.sla", file="assets/sign.sla", size=4, sha256="")
    with pytest.raises(AssetError, match="Couldn't read kit/sign.sla"):
        copy_with_folder("kit/sign.sla", tmp_path)


def test_a_delete_when_storage_is_down_still_deletes_the_record(
    unreachable: None, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
) -> None:
    Asset.objects.create(path="logo.png", file="assets/logo.png", size=4, sha256="")
    with django_capture_on_commit_callbacks(execute=True):
        delete_asset("logo.png")
    assert not Asset.objects.exists()


class UnfetchedStream(io.BytesIO):
    """A bucket file's bytes, which S3 fetches only when the file is first used."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    @property
    def closed(self) -> bool:
        raise self.error


class FailsAfterOpening(InMemoryStorage):
    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    def _open(self, name: str, mode: str = "rb") -> File[bytes]:
        return File(UnfetchedStream(self.error), name)


class RetriesRunOut(InMemoryStorage):
    def _open(self, name: str, mode: str = "rb") -> File[bytes]:
        raise RetriesExceededError(ReadTimeoutError(endpoint_url="https://storage.example.org"))


class RefusesWrites(InMemoryStorage):
    def _save(self, name: str, content: File[bytes]) -> str:
        raise EndpointConnectionError(endpoint_url="https://storage.example.org")


def use_storage(monkeypatch: pytest.MonkeyPatch, storage: InMemoryStorage) -> None:
    monkeypatch.setattr(storing, "default_storage", storage)
    monkeypatch.setattr(views, "default_storage", storage)


@pytest.mark.parametrize(
    "error",
    [
        ClientError({"Error": {"Code": "503", "Message": "Slow Down"}}, "GetObject"),
        RetriesExceededError(ReadTimeoutError(endpoint_url="https://storage.example.org")),
    ],
    ids=["refused", "retries-exhausted"],
)
def test_a_download_whose_bytes_fail_after_opening_says_so(
    client: Client, manager: User, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    use_storage(monkeypatch, FailsAfterOpening(error))
    Asset.objects.create(path="logo.png", file="assets/logo.png", size=4, sha256="")
    assert client.get("/assets/files/logo.png").status_code == 503


def test_copying_out_when_downloads_keep_failing_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_storage(monkeypatch, RetriesRunOut())
    Asset.objects.create(path="kit/sign.sla", file="assets/sign.sla", size=4, sha256="")
    with pytest.raises(AssetError, match="Couldn't read kit/sign.sla"):
        copy_with_folder("kit/sign.sla", tmp_path)


def test_copying_out_stops_when_its_last_file_runs_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [0.0]

    class SlowStorage(InMemoryStorage):
        def open(self, name: str, mode: str = "rb") -> File[bytes]:
            now[0] += storing.COPY_BUDGET_SECONDS + 1
            return super().open(name, mode)

    use_storage(monkeypatch, SlowStorage())
    monkeypatch.setattr(storing, "monotonic", lambda: now[0])
    stored("kit/sign.sla")
    with pytest.raises(AssetError, match="took over"):
        copy_with_folder("kit/sign.sla", tmp_path)


def test_an_upload_when_storage_is_down_says_so_and_keeps_nothing(
    client: Client, manager: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_storage(monkeypatch, RefusesWrites())
    response = client.post(
        "/assets/upload/", {"folder": "", "file": [ContentFile(b"1", name="one.png")]}
    )
    assert response.status_code == 503
    assert "nothing was uploaded" in response.content.decode()
    assert not Asset.objects.exists()


def test_a_file_whose_bytes_are_gone_is_not_found(client: Client, manager: User) -> None:
    default_storage.delete(stored("logo.png").stored_name)
    assert client.get("/assets/files/logo.png").status_code == 404
    assert Asset.objects.exists()


def test_a_file_can_be_deleted(client: Client, manager: User) -> None:
    stored("logo.png")
    response = client.post("/assets/delete/", {"path": "logo.png"})
    assert response.status_code == 302
    assert not Asset.objects.exists()
    assert client.post("/assets/delete/", {"path": "logo.png"}).status_code == 404
