"""Production settings, loaded as a module of their own so they can't touch Django's."""

import importlib.util
import secrets
from collections.abc import Iterable
from types import ModuleType

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string

from signs.web import settings as development_settings

# What .railway/railway.ts wires to the bucket's credentials.
BUCKET_VARIABLES = (
    "BUCKET",
    "BUCKET_ENDPOINT",
    "BUCKET_REGION",
    "BUCKET_ACCESS_KEY_ID",
    "BUCKET_SECRET_ACCESS_KEY",
)


def production_environment() -> dict[str, str]:
    secret_names = (
        "DJANGO_SECRET_KEY",
        "SIGNS_API_TOKEN",
        "FLIPFIX_API_KEY",
        "FLIPFIX_OAUTH_CLIENT_ID",
        "FLIPFIX_OAUTH_CLIENT_SECRET",
        "BUCKET_ACCESS_KEY_ID",
        "BUCKET_SECRET_ACCESS_KEY",
    )
    return {
        "SIGNS_ENVIRONMENT": "production",
        "DATABASE_URL": "sqlite://",
        "ALLOWED_HOSTS": "signs.example.org",
        "BUCKET": "signs-files",
        "BUCKET_ENDPOINT": "https://storage.example.org",
        "BUCKET_REGION": "auto",
        **{name: secrets.token_hex(16) for name in secret_names},
    }


def load_settings(
    monkeypatch: pytest.MonkeyPatch, environment: dict[str, str], without: Iterable[str] = ()
) -> ModuleType:
    """Run the settings file with this environment, less the names `without`."""
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    for name in without:
        monkeypatch.delenv(name)
    spec = importlib.util.spec_from_file_location(
        "production_settings", development_settings.__file__
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_production_keeps_uploads_in_the_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    environment = production_environment()
    storage = load_settings(monkeypatch, environment).STORAGES["default"]
    assert storage["BACKEND"] == "storages.backends.s3.S3Storage"
    # Building the storage as Django does refuses an option it doesn't know.
    bucket = import_string(storage["BACKEND"])(**storage["OPTIONS"])
    assert bucket.bucket_name == "signs-files"
    assert bucket.endpoint_url == "https://storage.example.org"
    assert bucket.access_key == environment["BUCKET_ACCESS_KEY_ID"]
    assert bucket.secret_key == environment["BUCKET_SECRET_ACCESS_KEY"]
    assert not bucket.file_overwrite
    assert bucket.client_config.s3 == {"addressing_style": "virtual"}
    assert bucket.client_config.read_timeout < 60


@pytest.mark.parametrize("missing", BUCKET_VARIABLES)
def test_production_refuses_to_start_without_its_bucket(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    with pytest.raises(ImproperlyConfigured, match=missing):
        load_settings(monkeypatch, production_environment(), without=[missing])
