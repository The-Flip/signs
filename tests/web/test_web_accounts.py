import secrets
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from authlib.integrations.base_client import OAuthError
from django.http import HttpRequest
from django.test import Client
from django.utils import timezone
from pytest_django.fixtures import Settings

from signs.web.accounts import views
from signs.web.accounts.identity import (
    CAPABILITIES_CLAIM,
    ClaimsError,
    Identity,
    identity_from_claims,
)
from signs.web.accounts.models import User
from signs.web.accounts.session import SESSION_KEY, SIGNED_IN_AT_KEY
from signs.web.routing import Capability

CLAIMS = {
    "sub": "17",
    "preferred_username": "pat",
    "name": "Pat Flipper",
    "email": "pat@example.com",
    CAPABILITIES_CLAIM: ["edit_signs"],
}


class FakeFlipFix:
    """FlipFix's side of the callback: the token exchange and the person's claims."""

    def __init__(
        self, claims: dict[str, Any] | None = None, error: Exception | None = None
    ) -> None:
        self.claims = claims or CLAIMS
        self.error = error

    def authorize_access_token(self, request: HttpRequest) -> dict[str, str]:
        if self.error:
            raise self.error
        return {"access_token": secrets.token_hex(16)}

    def userinfo(self, token: dict[str, str]) -> dict[str, Any]:
        return self.claims


@pytest.fixture
def flipfix(monkeypatch: pytest.MonkeyPatch) -> Callable[..., FakeFlipFix]:
    def answering(**kwargs: Any) -> FakeFlipFix:
        fake = FakeFlipFix(**kwargs)
        monkeypatch.setattr(views, "flipfix_client", lambda: fake)
        return fake

    return answering


def test_claims_become_an_identity() -> None:
    assert identity_from_claims(CLAIMS) == Identity(
        sub="17",
        username="pat",
        name="Pat Flipper",
        email="pat@example.com",
        capabilities=frozenset({Capability.EDIT_SIGNS}),
    )


def test_capabilities_signs_does_not_know_are_dropped() -> None:
    identity = identity_from_claims({"sub": "17", CAPABILITIES_CLAIM: ["fly", "edit_signs", 3]})
    assert identity.capabilities == {Capability.EDIT_SIGNS}


def test_missing_claims_other_than_sub_are_blank() -> None:
    identity = identity_from_claims({"sub": "17"})
    assert (identity.username, identity.name, identity.email) == ("", "", "")
    assert identity.capabilities == frozenset()


@pytest.mark.parametrize(
    "claims", [{}, {"sub": ""}, {"sub": 17}, {"sub": "17", CAPABILITIES_CLAIM: "edit_signs"}]
)
def test_unusable_claims_are_refused(claims: dict[str, Any]) -> None:
    with pytest.raises(ClaimsError):
        identity_from_claims(claims)


@pytest.mark.django_db
def test_login_sends_the_person_to_flipfix_with_pkce(client: Client) -> None:
    response = client.get("/login/", {"next": "/somewhere/"})
    assert response.status_code == 302
    location = urlsplit(response["Location"])
    query = parse_qs(location.query)
    assert f"{location.scheme}://{location.netloc}{location.path}" == (
        "https://flipfix.test/oauth/authorize/"
    )
    assert query["client_id"] == ["signs-test"]
    assert query["redirect_uri"] == ["http://testserver/login/callback/"]
    assert query["scope"] == ["openid profile email capabilities"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"] and query["nonce"] and query["code_challenge"]
    assert client.session[views.NEXT_KEY] == "/somewhere/"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "next_url", ["https://evil.example/", "//evil.example/", "/\\evil.example"]
)
def test_login_will_not_send_the_person_off_the_site_afterward(
    client: Client, next_url: str
) -> None:
    client.get("/login/", {"next": next_url})
    assert client.session[views.NEXT_KEY] == "/"


@pytest.mark.django_db
def test_callback_signs_the_person_in_and_returns_them(
    client: Client, flipfix: Callable[..., FakeFlipFix]
) -> None:
    client.get("/login/", {"next": "/somewhere/"})
    flipfix()
    response = client.get("/login/callback/", {"code": "c", "state": "s"})
    assert response.status_code == 302
    assert response["Location"] == "/somewhere/"
    user = User.objects.get(flipfix_sub="17")
    assert (user.username, user.name, user.email) == ("pat", "Pat Flipper", "pat@example.com")
    assert not user.has_usable_password()
    assert client.session["_auth_user_id"] == str(user.pk)
    assert client.session[SESSION_KEY] == ["edit_signs"]
    signed_in_at = datetime.fromisoformat(client.session[SIGNED_IN_AT_KEY])
    assert timezone.now() - signed_in_at < timedelta(minutes=1)


@pytest.mark.django_db
def test_signing_in_again_refreshes_who_the_person_is_and_what_they_may_do(
    client: Client, flipfix: Callable[..., FakeFlipFix]
) -> None:
    flipfix()
    client.get("/login/callback/")
    flipfix(claims={**CLAIMS, "name": "Pat Renamed", CAPABILITIES_CLAIM: []})
    client.get("/login/callback/")
    assert User.objects.get().name == "Pat Renamed"
    assert client.session[SESSION_KEY] == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("fake", "status"),
    [
        ({"error": OAuthError(error="access_denied")}, 400),
        ({"error": requests.ConnectionError("FlipFix is down")}, 502),
        ({"claims": {"name": "No Sub"}}, 400),
    ],
    ids=["refused", "unreachable", "claims"],
)
def test_a_failed_callback_signs_nobody_in(
    client: Client, flipfix: Callable[..., FakeFlipFix], fake: dict[str, Any], status: int
) -> None:
    flipfix(**fake)
    response = client.get("/login/callback/")
    assert response.status_code == status
    assert "_auth_user_id" not in client.session
    assert not User.objects.exists()


@pytest.mark.django_db
def test_logout_needs_a_post(client: Client, flipfix: Callable[..., FakeFlipFix]) -> None:
    flipfix()
    client.get("/login/callback/")
    assert client.get("/logout/").status_code == 405
    assert "_auth_user_id" in client.session


@pytest.mark.django_db
def test_logout_ends_the_session(client: Client, flipfix: Callable[..., FakeFlipFix]) -> None:
    flipfix()
    client.get("/login/callback/")
    response = client.post("/logout/")
    assert response.status_code == 200
    assert "_auth_user_id" not in client.session
    assert client.get("/").status_code == 302


@pytest.mark.django_db
def test_without_flipfix_settings_or_dev_login_nobody_can_sign_in(
    client: Client, web_settings: Settings
) -> None:
    web_settings.FLIPFIX_OAUTH_CLIENT_SECRET = ""
    assert client.get("/login/").status_code == 503


def test_dev_login_does_not_exist_unless_enabled(client: Client) -> None:
    assert client.get("/login/dev/").status_code == 404
    assert client.post("/login/dev/").status_code == 404


@pytest.mark.django_db
def test_login_without_flipfix_goes_to_dev_login_when_enabled(
    client: Client, web_settings: Settings
) -> None:
    web_settings.FLIPFIX_OAUTH_CLIENT_SECRET = ""
    web_settings.SIGNS_DEV_LOGIN = True
    response = client.get("/login/", {"next": "/somewhere/"})
    assert response["Location"] == "/login/dev/?next=%2Fsomewhere%2F"


@pytest.mark.django_db
def test_dev_login_signs_in_with_the_chosen_capabilities(
    client: Client, web_settings: Settings
) -> None:
    web_settings.SIGNS_DEV_LOGIN = True
    assert client.get("/login/dev/").status_code == 200
    response = client.post("/login/dev/?next=/somewhere/", {"capabilities": ["print_passes"]})
    assert response["Location"] == "/somewhere/"
    assert client.session[SESSION_KEY] == ["print_passes"]
