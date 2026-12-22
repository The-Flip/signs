"""Signing in and out through FlipFix, and the development stand-in for it."""

import logging
from urllib.parse import urlencode

import requests
from authlib.common.errors import AuthlibBaseError
from django.conf import settings
from django.contrib.auth import logout as end_session
from django.http import Http404, HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from signs.web.accounts.flipfix_oidc import flipfix_client, oidc_config
from signs.web.accounts.identity import (
    ClaimsError,
    Identity,
    identity_from_claims,
    known_capabilities,
    sign_in,
)
from signs.web.routing import Capability

log = logging.getLogger(__name__)

NEXT_KEY = "signs_next"
DEV_USER_SUB = "dev"


def safe_next(request: HttpRequest, value: str | None) -> str:
    """Where to go after signing in: `value` if it's on this site, else the home page."""
    if value and url_has_allowed_host_and_scheme(
        value, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return value
    return reverse("home")


@require_GET
def login(request: HttpRequest) -> HttpResponseBase:
    """Send the person to FlipFix to sign in, or to the development sign-in."""
    destination = safe_next(request, request.GET.get("next"))
    if oidc_config() is None:
        if settings.SIGNS_DEV_LOGIN:
            return redirect(f"{reverse('dev-login')}?{urlencode({'next': destination})}")
        return render(request, "accounts/login_unavailable.html", status=503)
    request.session[NEXT_KEY] = destination
    return flipfix_client().authorize_redirect(
        request, request.build_absolute_uri(reverse("callback"))
    )


@require_GET
def callback(request: HttpRequest) -> HttpResponseBase:
    """Finish signing in once FlipFix sends the person back."""
    client = flipfix_client()
    try:
        token = client.authorize_access_token(request)
        identity = identity_from_claims(client.userinfo(token=token))
    except (AuthlibBaseError, ClaimsError) as error:
        # Refused, abandoned or forged: the ID token, state or claims didn't check out.
        log.warning("Sign-in through FlipFix failed: %s", error)
        return render(request, "accounts/login_failed.html", status=400)
    except requests.RequestException as error:
        log.warning("Couldn't reach FlipFix to finish signing in: %s", error)
        return render(request, "accounts/login_failed.html", status=502)
    destination = request.session.pop(NEXT_KEY, None)
    sign_in(request, identity)
    return redirect(safe_next(request, destination))


@require_POST
def logout(request: HttpRequest) -> HttpResponse:
    end_session(request)
    return render(request, "accounts/logged_out.html")


@require_http_methods(["GET", "POST"])
def dev_login(request: HttpRequest) -> HttpResponseBase:
    """Sign in as a made-up person with chosen capabilities, without FlipFix.

    It exists only in development, so gating can be tried without a FlipFix account.
    """
    if not settings.SIGNS_DEV_LOGIN:
        raise Http404
    destination = safe_next(request, request.GET.get("next"))
    if request.method == "POST":
        chosen = request.POST.getlist("capabilities")
        identity = Identity(
            sub=DEV_USER_SUB,
            username="dev",
            name="Developer",
            email="",
            capabilities=known_capabilities(chosen),
        )
        sign_in(request, identity)
        return redirect(destination)
    context = {"capabilities": list(Capability), "next": destination}
    return render(request, "accounts/dev_login.html", context)
