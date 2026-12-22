"""What a signed-in person may do, as FlipFix said when they signed in."""

from collections.abc import Iterable

from django.http import HttpRequest

from signs.web.routing import Capability

SESSION_KEY = "capabilities"


def store_capabilities(request: HttpRequest, granted: Iterable[Capability]) -> None:
    request.session[SESSION_KEY] = sorted(granted)


def capabilities_of(request: HttpRequest) -> frozenset[Capability]:
    """The person's capabilities, ignoring any that this version of Signs doesn't know."""
    if not request.user.is_authenticated:
        return frozenset()
    stored = request.session.get(SESSION_KEY, [])
    return frozenset(Capability(slug) for slug in stored if slug in Capability)
