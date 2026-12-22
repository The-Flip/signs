"""The OpenID Connect client that signs people in through FlipFix."""

import functools
from dataclasses import dataclass

from authlib.integrations.django_client import DjangoOAuth2App, OAuth
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

SCOPES = "openid profile email capabilities"
TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class OidcConfig:
    provider_url: str
    client_id: str
    client_secret: str


def oidc_config() -> OidcConfig | None:
    """FlipFix's OAuth settings, or None where they aren't set, as in development."""
    client_id: str = settings.FLIPFIX_OAUTH_CLIENT_ID
    client_secret: str = settings.FLIPFIX_OAUTH_CLIENT_SECRET
    if not (client_id and client_secret):
        return None
    return OidcConfig(settings.FLIPFIX_URL.rstrip("/"), client_id, client_secret)


def flipfix_client() -> DjangoOAuth2App:
    config = oidc_config()
    if config is None:
        raise ImproperlyConfigured("Set FLIPFIX_OAUTH_CLIENT_ID and FLIPFIX_OAUTH_CLIENT_SECRET")
    return _client(config)


@functools.cache
def _client(config: OidcConfig) -> DjangoOAuth2App:
    """A client for one configuration, kept so FlipFix's signing keys are fetched once.

    FlipFix's endpoints are given rather than discovered, which saves a request and
    keeps the issuer we expect fixed.
    """
    url = config.provider_url
    client: DjangoOAuth2App = OAuth().register(
        "flipfix",
        client_id=config.client_id,
        client_secret=config.client_secret,
        authorize_url=f"{url}/oauth/authorize/",
        access_token_url=f"{url}/oauth/token/",
        userinfo_endpoint=f"{url}/oauth/userinfo/",
        jwks_uri=f"{url}/.well-known/jwks.json",
        issuer=url,
        client_kwargs={
            "scope": SCOPES,
            "code_challenge_method": "S256",
            "default_timeout": TIMEOUT_SECONDS,
        },
    )
    return client
