"""Django settings.

`SIGNS_ENVIRONMENT` picks `development` (the default) or `production`. Secrets and
hosts come from the environment, and production refuses to start without them.
"""

import os
import secrets
from datetime import timedelta
from pathlib import Path

import dj_database_url
import django_stubs_ext
from botocore.config import Config
from django.core.exceptions import ImproperlyConfigured

# Lets classes such as ModelForm take type parameters at run time, as the stubs do.
django_stubs_ext.monkeypatch()

REPO_ROOT = Path(__file__).resolve().parents[3]

ENVIRONMENTS = ("development", "production")
ENVIRONMENT = os.environ.get("SIGNS_ENVIRONMENT", "development")
if ENVIRONMENT not in ENVIRONMENTS:
    raise ImproperlyConfigured(f"SIGNS_ENVIRONMENT must be one of {', '.join(ENVIRONMENTS)}")
PRODUCTION = ENVIRONMENT == "production"


def env(name: str, default: str = "") -> str:
    """An environment variable, which production requires unless it has a default."""
    value = os.environ.get(name, "").strip() or default
    if PRODUCTION and not value:
        raise ImproperlyConfigured(f"Set {name}")
    return value


DEBUG = not PRODUCTION

DEVELOPMENT_SECRET_KEY_FILE = REPO_ROOT / "data" / "web-secret-key"


def development_secret_key() -> str:
    """This computer's own key, made once, so you stay signed in across reloads."""
    if not DEVELOPMENT_SECRET_KEY_FILE.exists():
        # Written whole and then linked into place, so no one reads it half made.
        draft = DEVELOPMENT_SECRET_KEY_FILE.with_name(f".web-secret-key-{os.getpid()}")
        draft.touch(mode=0o600)
        draft.write_text(secrets.token_urlsafe(50))
        try:
            DEVELOPMENT_SECRET_KEY_FILE.hardlink_to(draft)
        except FileExistsError:
            pass  # Another command made it first; use theirs.
        finally:
            draft.unlink()
    key = DEVELOPMENT_SECRET_KEY_FILE.read_text().strip()
    if not key:
        raise ImproperlyConfigured(f"{DEVELOPMENT_SECRET_KEY_FILE} is empty; delete it")
    return key


# Production refuses to start without one; development makes its own.
SECRET_KEY = env("DJANGO_SECRET_KEY") or development_secret_key()
ALLOWED_HOSTS = env("ALLOWED_HOSTS", "" if PRODUCTION else "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "signs.web",
    "signs.web.accounts",
    "signs.web.machines",
    "signs.web.assets",
    "signs.web.passes",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "signs.web.middleware.AccessMiddleware",
]

ROOT_URLCONF = "signs.web.urls"
WSGI_APPLICATION = "signs.web.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "signs.web.context_processors.capabilities",
            ],
        },
    },
]

DATABASES = {
    "default": dj_database_url.parse(
        env(
            "DATABASE_URL", "" if PRODUCTION else f"sqlite:///{REPO_ROOT / 'data' / 'web.sqlite3'}"
        ),
        conn_max_age=600,
        conn_health_checks=True,
    )
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "login"

# Without this, phones and the always-on front desk tablet would be signed out
# whenever the browser closes. Capabilities are refreshed at each sign-in, so one
# that FlipFix takes away lasts until the session ends.
SESSION_COOKIE_AGE = int(timedelta(days=30).total_seconds())

LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/Chicago"
USE_TZ = True

STATIC_URL = "static/"

# FlipFix signs people in, and says what they may do in Signs.
FLIPFIX_URL = env("FLIPFIX_URL", "https://flipfix.theflip.museum")
FLIPFIX_OAUTH_CLIENT_ID = env("FLIPFIX_OAUTH_CLIENT_ID")
FLIPFIX_OAUTH_CLIENT_SECRET = env("FLIPFIX_OAUTH_CLIENT_SECRET")

# The bearer token programs such as the CLI use. Blank refuses every one.
SIGNS_API_TOKEN = env("SIGNS_API_TOKEN")

# Uploaded files, such as templates, which only views that check access serve, so
# they have no MEDIA_URL. Development keeps them on disk; production in a bucket.
MEDIA_ROOT = REPO_ROOT / "data" / "media"
STORAGES: dict[str, dict[str, object]] = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# The uploaded Scribus template the edit page's PDF preview fills, by its path
# among the files, such as machine-signs/template.sla. It's optional, even in
# production, so it doesn't use env(). Without it, there's no PDF preview.
SIGNS_MACHINE_TEMPLATE_ASSET = os.environ.get("SIGNS_MACHINE_TEMPLATE_ASSET", "").strip()
# Likewise the Inkscape template passes print from, such as passes/pass.svg. Without
# it, nothing prints.
SIGNS_PASS_TEMPLATE_ASSET = os.environ.get("SIGNS_PASS_TEMPLATE_ASSET", "").strip()

# signs.flipfix reads the machine list's key itself; production just insists on it.
env("FLIPFIX_API_KEY")

# Signing in as anyone, with any capability, when developing without FlipFix.
SIGNS_DEV_LOGIN = not PRODUCTION and not (FLIPFIX_OAUTH_CLIENT_ID and FLIPFIX_OAUTH_CLIENT_SECRET)

if PRODUCTION:
    # Where the image's build collects static files, for WhiteNoise to serve.
    STATIC_ROOT = REPO_ROOT / "staticfiles"
    CSRF_TRUSTED_ORIGINS = [f"https://{host}" for host in ALLOWED_HOSTS]
    # Railway's health check names this host.
    ALLOWED_HOSTS.append("healthcheck.railway.app")
    # Railway ends TLS at its proxy, which says so in this header.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    # Railway's health check comes over plain HTTP from inside its network.
    SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(timedelta(days=365).total_seconds())
    STORAGES["staticfiles"] = {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"}
    # Railway's bucket, by the names .railway/railway.ts gives its credentials.
    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": env("BUCKET"),
            "endpoint_url": env("BUCKET_ENDPOINT"),
            "region_name": env("BUCKET_REGION"),
            "access_key": env("BUCKET_ACCESS_KEY_ID"),
            "secret_key": env("BUCKET_SECRET_ACCESS_KEY"),
            "client_config": Config(
                # Railway's buckets are addressed by host, as bucket.endpoint.
                s3={"addressing_style": "virtual"},
                # Give up on a bucket that's down well inside Gunicorn's timeout,
                # so the page says so rather than the worker being killed.
                connect_timeout=5,
                read_timeout=20,
                retries={"mode": "standard", "max_attempts": 2},
            ),
            # Each upload has a name of its own; never replace one quietly.
            "file_overwrite": False,
        },
    }

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
