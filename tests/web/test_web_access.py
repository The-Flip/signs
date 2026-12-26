from collections.abc import Callable, Iterator
from datetime import timedelta

import pytest
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone
from pytest_django.fixtures import Settings

from signs.web.accounts.models import User
from signs.web.accounts.session import SIGNED_IN_AT_KEY
from signs.web.routing import Capability, access_of

type SignIn = Callable[..., User]

ACCESS_URLS = pytest.mark.urls("tests.web.access_test_urls")


def patterns(resolver: URLResolver) -> Iterator[URLPattern]:
    for entry in resolver.url_patterns:
        if isinstance(entry, URLResolver):
            yield from patterns(entry)
        else:
            yield entry


def test_every_route_declares_who_may_reach_it() -> None:
    undeclared = [str(p.pattern) for p in patterns(get_resolver()) if access_of(p.callback) is None]
    assert undeclared == []


@ACCESS_URLS
def test_a_route_without_declared_access_is_refused_even_when_signed_in(
    client: Client, sign_in: SignIn
) -> None:
    sign_in(*Capability)
    assert client.get("/undeclared/").status_code == 403


@ACCESS_URLS
def test_anyone_reaches_an_always_public_route(client: Client) -> None:
    assert client.get("/public/").status_code == 200


@ACCESS_URLS
@pytest.mark.django_db
@pytest.mark.parametrize("url", ["/signed-in/", "/editors/"])
def test_someone_signed_out_is_sent_to_sign_in_and_back(client: Client, url: str) -> None:
    response = client.get(url)
    assert response.status_code == 302
    assert response["Location"] == f"/login/?next={url}"


@ACCESS_URLS
def test_anyone_signed_in_reaches_an_authenticated_route(client: Client, sign_in: SignIn) -> None:
    sign_in()
    assert client.get("/signed-in/").status_code == 200


@ACCESS_URLS
def test_a_capability_route_is_refused_without_the_capability(
    client: Client, sign_in: SignIn
) -> None:
    sign_in(Capability.PRINT_PASSES)
    response = client.get("/editors/")
    assert response.status_code == 403
    assert "edit_signs" in response.content.decode()


@ACCESS_URLS
def test_a_capability_route_admits_someone_with_the_capability(
    client: Client, sign_in: SignIn
) -> None:
    sign_in(Capability.EDIT_SIGNS)
    assert client.get("/editors/").status_code == 200


def signed_in_ago(client: Client, age: timedelta | None) -> None:
    """Move the session's sign-in back by `age`, or with None, forget when it was."""
    session = client.session
    if age is None:
        del session[SIGNED_IN_AT_KEY]
    else:
        session[SIGNED_IN_AT_KEY] = (timezone.now() - age).isoformat()
    session.save()


@ACCESS_URLS
def test_a_fresh_route_admits_a_recent_sign_in(client: Client, sign_in: SignIn) -> None:
    sign_in(Capability.PRINT_PASSES)
    signed_in_ago(client, timedelta(hours=11))
    assert client.get("/fresh/").status_code == 200


@ACCESS_URLS
@pytest.mark.parametrize("age", [timedelta(hours=13), None], ids=["old", "unknown"])
def test_a_fresh_route_sends_an_older_sign_in_through_flipfix_again(
    client: Client, sign_in: SignIn, age: timedelta | None
) -> None:
    sign_in(Capability.PRINT_PASSES)
    signed_in_ago(client, age)
    response = client.get("/fresh/")
    assert response.status_code == 302
    assert response["Location"] == "/login/?next=/fresh/"


@ACCESS_URLS
def test_other_routes_ignore_how_long_ago_someone_signed_in(
    client: Client, sign_in: SignIn
) -> None:
    sign_in(Capability.EDIT_SIGNS)
    signed_in_ago(client, timedelta(days=29))
    assert client.get("/editors/").status_code == 200


@ACCESS_URLS
def test_a_service_route_admits_the_service_token(client: Client, web_settings: Settings) -> None:
    token = web_settings.SIGNS_API_TOKEN
    response = client.get("/service/", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200


@ACCESS_URLS
@pytest.mark.parametrize(
    "authorization", ["", "Bearer", "Bearer wrong", "Basic {token}", "Bearer {token}x", "Bearer é"]
)
def test_a_service_route_refuses_anything_but_the_service_token(
    client: Client, web_settings: Settings, authorization: str
) -> None:
    header = authorization.format(token=web_settings.SIGNS_API_TOKEN)
    response = client.get("/service/", headers={"Authorization": header})
    assert response.status_code == 401


@ACCESS_URLS
def test_a_service_route_refuses_everyone_when_no_token_is_set(
    client: Client, web_settings: Settings
) -> None:
    web_settings.SIGNS_API_TOKEN = ""
    response = client.get("/service/", headers={"Authorization": "Bearer "})
    assert response.status_code == 401


@ACCESS_URLS
@pytest.mark.django_db
def test_a_signed_in_browser_is_not_a_service(client: Client, sign_in: SignIn) -> None:
    sign_in(*Capability)
    assert client.get("/service/").status_code == 401


@pytest.mark.django_db
def test_health_check_is_public(client: Client) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.content == b"ok"
