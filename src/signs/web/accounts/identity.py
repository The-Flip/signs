"""Turning what FlipFix says about a person into a signed-in Signs user."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from django.contrib.auth import login
from django.contrib.auth.hashers import make_password
from django.http import HttpRequest

from signs.web.accounts.models import User
from signs.web.accounts.session import store_capabilities
from signs.web.routing import Capability

CAPABILITIES_CLAIM = "https://flipfix.theflip.museum/capabilities"
MODEL_BACKEND = "django.contrib.auth.backends.ModelBackend"


class ClaimsError(Exception):
    """FlipFix's description of a person couldn't be used."""


@dataclass(frozen=True)
class Identity:
    """A person, as FlipFix describes them."""

    sub: str
    username: str
    name: str
    email: str
    capabilities: frozenset[Capability]


def identity_from_claims(claims: Mapping[str, Any]) -> Identity:
    """Read FlipFix's OIDC claims, dropping capabilities this version doesn't know."""
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise ClaimsError("FlipFix didn't say who you are")
    slugs = claims.get(CAPABILITIES_CLAIM, [])
    if not isinstance(slugs, list):
        raise ClaimsError("FlipFix sent capabilities that aren't a list")
    return Identity(
        sub=sub,
        username=_text(claims, "preferred_username"),
        name=_text(claims, "name"),
        email=_text(claims, "email"),
        capabilities=known_capabilities(slugs),
    )


def known_capabilities(slugs: Iterable[object]) -> frozenset[Capability]:
    return frozenset(
        Capability(slug) for slug in slugs if isinstance(slug, str) and slug in Capability
    )


def _text(claims: Mapping[str, Any], key: str) -> str:
    value = claims.get(key, "")
    return value if isinstance(value, str) else ""


def sign_in(request: HttpRequest, identity: Identity) -> User:
    """Sign the person in, recording who they are and what they may do now."""
    details = {"username": identity.username, "name": identity.name, "email": identity.email}
    user, _ = User.objects.update_or_create(
        flipfix_sub=identity.sub,
        defaults=details,
        create_defaults={**details, "password": make_password(None)},
    )
    login(request, user, backend=MODEL_BACKEND)
    # After login(), which starts a fresh session, so these belong to the new one.
    store_capabilities(request, identity.capabilities)
    return user
