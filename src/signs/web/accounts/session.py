"""What a signed-in person may do, as FlipFix said when they signed in."""

from collections.abc import Iterable
from datetime import datetime, timedelta

from django.core.exceptions import PermissionDenied
from django.http import HttpRequest
from django.utils import timezone

from signs.web.accounts.models import User
from signs.web.routing import Capability, known_capabilities

SESSION_KEY = "capabilities"
SIGNED_IN_AT_KEY = "signed_in_at"


def store_capabilities(request: HttpRequest, granted: Iterable[Capability]) -> None:
    """Keep what FlipFix granted, and when, since capabilities are only read at sign-in."""
    request.session[SESSION_KEY] = sorted(granted)
    request.session[SIGNED_IN_AT_KEY] = timezone.now().isoformat()


def signed_in_within(request: HttpRequest, age: timedelta) -> bool:
    """Whether the person signed in, and so had their capabilities read, this recently."""
    stored = request.session.get(SIGNED_IN_AT_KEY)
    try:
        signed_in_at = datetime.fromisoformat(stored) if isinstance(stored, str) else None
    except ValueError:
        signed_in_at = None
    return signed_in_at is not None and timezone.now() - signed_in_at <= age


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
