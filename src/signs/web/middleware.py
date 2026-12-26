"""Enforces the access each route declares in `signs.web.routing`."""

import hmac
import logging
from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.http import HttpRequest, JsonResponse
from django.http.response import HttpResponseBase
from django.shortcuts import render

from signs.web.accounts.session import capabilities_of, signed_in_within
from signs.web.routing import (
    AlwaysPublic,
    Authenticated,
    RequiresCapability,
    Service,
    access_of,
)

log = logging.getLogger(__name__)


class AccessMiddleware:
    """Lets a request reach a view only if the view's declared access allows it.

    A view with no declared access is refused, so a forgotten declaration fails closed.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponseBase:
        return self.get_response(request)

    def process_view(
        self,
        request: HttpRequest,
        view_func: Callable[..., HttpResponseBase],
        view_args: tuple[Any, ...],
        view_kwargs: dict[str, Any],
    ) -> HttpResponseBase | None:
        match access_of(view_func):
            case AlwaysPublic():
                return None
            case Service():
                return None if has_service_token(request) else unauthorized()
            case Authenticated():
                return None if request.user.is_authenticated else sign_in_first(request)
            case RequiresCapability(capability, fresh_within):
                if not request.user.is_authenticated:
                    return sign_in_first(request)
                if fresh_within and not signed_in_within(request, fresh_within):
                    # FlipFix usually remembers the person, so this is a redirect or two.
                    return sign_in_first(request)
                if capability in capabilities_of(request):
                    return None
                context = {"capability": capability}
                return render(request, "403.html", context, status=403)
            case None:
                log.error("Refused %s: its view declares no access", request.path)
                return render(request, "403.html", status=403)


def sign_in_first(request: HttpRequest) -> HttpResponseBase:
    return redirect_to_login(request.get_full_path())


def unauthorized() -> JsonResponse:
    return JsonResponse({"error": "A valid bearer token is required"}, status=401)


def has_service_token(request: HttpRequest) -> bool:
    """Whether the request carries the service token, compared in constant time.

    Bytes, not str: `compare_digest` raises on a str with non-ASCII characters.
    """
    expected: str = settings.SIGNS_API_TOKEN
    scheme, _, provided = request.headers.get("Authorization", "").partition(" ")
    if not expected or scheme.lower() != "bearer" or not provided:
        return False
    return hmac.compare_digest(provided.encode(), expected.encode())
