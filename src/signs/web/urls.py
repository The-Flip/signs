from django.urls import include
from django.urls import path as django_path

from signs.web import views
from signs.web.accounts import views as accounts
from signs.web.routing import ALWAYS_PUBLIC, AUTHENTICATED, path

urlpatterns = [
    path("", views.home, access=AUTHENTICATED, name="home"),
    path("healthz", views.healthz, access=ALWAYS_PUBLIC, name="healthz"),
    path("login/", accounts.login, access=ALWAYS_PUBLIC, name="login"),
    path("login/callback/", accounts.callback, access=ALWAYS_PUBLIC, name="callback"),
    path("login/dev/", accounts.dev_login, access=ALWAYS_PUBLIC, name="dev-login"),
    path("logout/", accounts.logout, access=ALWAYS_PUBLIC, name="logout"),
    django_path("machines/", include("signs.web.machines.urls")),
]
