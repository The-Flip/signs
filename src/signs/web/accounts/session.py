"""What a signed-in person may do, as FlipFix said when they signed in."""

from collections.abc import Iterable

from django.core.exceptions import PermissionDenied
from django.http import HttpRequest

from signs.web.accounts.models import User
from signs.web.routing import Capability, known_capabilities

SESSION_KEY = "capabilities"


def store_capabilities(request: HttpRequest, granted: Iterable[Capability]) -> None:
    request.session[SESSION_KEY] = sorted(granted)


def capabilities_of(request: HttpRequest) -> frozenset[Capability]:
    """The person's capabilities, ignoring any that this version of Signs doesn't know."""
    if not request.user.is_authenticated:
        return frozenset()
    stored = request.session.get(SESSION_KEY, [])
    return known_capabilities(stored if isinstance(stored, list) else [])


def signed_in_user(request: HttpRequest) -> User:
    """The person behind a request the access middleware has already let through."""
    if not isinstance(request.user, User):
        raise PermissionDenied
    return request.user
