"""Who may reach each route, declared where the route is.

Every route goes through `path()` here, which needs an `access`. `AccessMiddleware`
enforces it, and refuses any view that didn't declare one, so a route can't be left
open by forgetting a check.
"""

import functools
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Any

from django.http import HttpRequest
from django.http.response import HttpResponseBase
from django.urls import URLPattern
from django.urls import path as django_path

type View = Callable[..., HttpResponseBase]


class Capability(StrEnum):
    """What FlipFix grants a person in Signs, as its `AppCapability` slugs."""

    EDIT_SIGNS = "edit_signs"
    PRINT_PASSES = "print_passes"
    FILL_CRT61 = "fill_crt61"
    MANAGE_ASSETS = "manage_assets"


def known_capabilities(slugs: Iterable[object]) -> frozenset[Capability]:
    """The capabilities among these slugs, ignoring any this version of Signs doesn't know."""
    return frozenset(
        Capability(slug) for slug in slugs if isinstance(slug, str) and slug in Capability
    )


@dataclass(frozen=True)
class AlwaysPublic:
    """Anyone, signed in or not: signing in itself, and the health check."""


@dataclass(frozen=True)
class Authenticated:
    """Anyone signed in through FlipFix."""


@dataclass(frozen=True)
class RequiresCapability:
    """Someone signed in whom FlipFix grants this capability.

    Capabilities are read at sign-in, so one revoked in FlipFix lasts until the session
    ends. With `fresh_within`, a sign-in older than that goes through FlipFix again.
    """

    capability: Capability
    fresh_within: timedelta | None = None


@dataclass(frozen=True)
class Service:
    """A program, such as the CLI, with the service token as its bearer token."""


type Access = AlwaysPublic | Authenticated | RequiresCapability | Service

ALWAYS_PUBLIC = AlwaysPublic()
AUTHENTICATED = Authenticated()
SERVICE = Service()


def capability(
    required: Capability, *, fresh_within: timedelta | None = None
) -> RequiresCapability:
    return RequiresCapability(required, fresh_within)


class GuardedView:
    """A view that carries its access, so the middleware can find it."""

    def __init__(self, view: View, access: Access) -> None:
        # Keeps the view's attributes, such as Django's csrf_exempt.
        functools.update_wrapper(self, view)
        self.view = view
        self.access = access

    def __call__(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        return self.view(request, *args, **kwargs)


def path(route: str, view: View, *, access: Access, name: str) -> URLPattern:
    """Django's `path()`, with who may reach the view."""
    return django_path(route, GuardedView(view, access), name=name)


def access_of(view: object) -> Access | None:
    """The access a view declared, or None if it wasn't routed through `path()`."""
    return view.access if isinstance(view, GuardedView) else None
