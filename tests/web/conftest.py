import secrets
from collections.abc import Callable

import pytest
from django.test import Client
from django.utils import timezone
from pytest_django.fixtures import Settings

from signs.web.accounts.models import User
from signs.web.accounts.session import SESSION_KEY, SIGNED_IN_AT_KEY
from signs.web.routing import Capability


@pytest.fixture(autouse=True)
def web_settings(settings: Settings) -> Settings:
    """FlipFix as production uses it, at an address nothing answers, whatever your environment says."""
    settings.FLIPFIX_URL = "https://flipfix.test"
    settings.FLIPFIX_OAUTH_CLIENT_ID = "signs-test"
    settings.FLIPFIX_OAUTH_CLIENT_SECRET = secrets.token_hex(16)
    settings.SIGNS_API_TOKEN = secrets.token_hex(16)
    settings.SIGNS_DEV_LOGIN = False
    settings.SIGNS_MACHINE_TEMPLATE_ASSET = ""
    settings.SIGNS_PASS_TEMPLATE_ASSET = ""
    # Uploaded files stay in memory, never in your development files.
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    }
    return settings


@pytest.fixture
def sign_in(client: Client, db: None) -> Callable[..., User]:
    """Signs the test client in, as FlipFix would with the capabilities given."""

    def signed_in(*capabilities: Capability) -> User:
        user = User.objects.create(flipfix_sub="42", username="pat", name="Pat Flipper")
        client.force_login(user)
        session = client.session
        session[SESSION_KEY] = sorted(capabilities)
        session[SIGNED_IN_AT_KEY] = timezone.now().isoformat()
        session.save()
        return user

    return signed_in
