"""Production settings, loaded as a module of their own so they can't touch Django's."""

import importlib.util
import os
import secrets
from types import ModuleType

import pytest
from django.core.exceptions import ImproperlyConfigured

from signs.web import settings as development_settings


def load_production_settings(monkeypatch: pytest.MonkeyPatch, **missing: None) -> ModuleType:
    """Run the settings file with production's environment, less any `missing` names."""
    values = {
        "SIGNS_ENVIRONMENT": "production",
        "DATABASE_URL": "sqlite://",
        "ALLOWED_HOSTS": "signs.example.org",
        "BUCKET": "signs-files",
        "BUCKET_ENDPOINT": "https://storage.example.org",
        "BUCKET_REGION": "auto",
        **{
            name: secrets.token_hex(16)
            for name in (
                "DJANGO_SECRET_KEY",
                "SIGNS_API_TOKEN",
                "FLIPFIX_API_KEY",
                "FLIPFIX_OAUTH_CLIENT_ID",
                "FLIPFIX_OAUTH_CLIENT_SECRET",
                "BUCKET_ACCESS_KEY_ID",
                "BUCKET_SECRET_ACCESS_KEY",
            )
        },
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    for name in missing:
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
    production = load_production_settings(monkeypatch)
    storage = production.STORAGES["default"]
    assert storage["BACKEND"] == "storages.backends.s3.S3Storage"
    assert storage["OPTIONS"] == {
        "bucket_name": "signs-files",
        "endpoint_url": "https://storage.example.org",
        "region_name": "auto",
        "access_key": os.environ["BUCKET_ACCESS_KEY_ID"],
        "secret_key": os.environ["BUCKET_SECRET_ACCESS_KEY"],
        "addressing_style": "virtual",
        "file_overwrite": False,
    }


@pytest.mark.parametrize("missing", ["BUCKET", "BUCKET_SECRET_ACCESS_KEY"])
def test_production_refuses_to_start_without_its_bucket(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    with pytest.raises(ImproperlyConfigured, match=missing):
        load_production_settings(monkeypatch, **{missing: None})
