"""The site's routes, and one with each kind of access, for the access tests."""

from datetime import timedelta

from django.http import HttpRequest, HttpResponse
from django.urls import path as undeclared_path

from signs.web import urls as site
from signs.web.routing import (
    ALWAYS_PUBLIC,
    AUTHENTICATED,
    SERVICE,
    Capability,
    capability,
    path,
)


def ok(request: HttpRequest) -> HttpResponse:
    return HttpResponse("ok")


urlpatterns = [
    path("public/", ok, access=ALWAYS_PUBLIC, name="public"),
    path("signed-in/", ok, access=AUTHENTICATED, name="signed-in"),
    path("editors/", ok, access=capability(Capability.EDIT_SIGNS), name="editors"),
    path(
        "fresh/",
        ok,
        access=capability(Capability.PRINT_PASSES, fresh_within=timedelta(hours=12)),
        name="fresh",
    ),
    path("service/", ok, access=SERVICE, name="service"),
    undeclared_path("undeclared/", ok, name="undeclared"),
    *site.urlpatterns,
]
