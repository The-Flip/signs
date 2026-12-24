"""Read machine sign content from the web app, which holds it now."""

import os
from pathlib import Path

import httpx

from signs.api_keys import read_api_key
from signs.machines import SignContent, load_sign_content
from signs.problems import MachineDataError
from signs.sign_text import MAIN_TEXT

URL_VARIABLE = "SIGNS_URL"
KEY_VARIABLE = "SIGNS_API_TOKEN"
CONTENT_PATH = "/api/v1/sign-content/"
TIMEOUT_SECONDS = 30
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def read_sign_content(data: Path | None = None) -> dict[str, SignContent]:
    """Sign content keyed by asset id: from the CSV at `data`, or else from the web app."""
    return load_sign_content(data) if data is not None else fetch_sign_content()


def content_url() -> str:
    """The content API's address. Only https carries the token, except to this computer."""
    base = os.environ.get(URL_VARIABLE, "").strip().rstrip("/")
    try:
        url = httpx.URL(f"{base}{CONTENT_PATH}")
    except httpx.InvalidURL:
        url = httpx.URL()  # No address at all, which is refused below.
    local = url.scheme == "http" and url.host in LOCAL_HOSTS
    if not (url.host and (url.scheme == "https" or local)):
        raise MachineDataError(
            f"Set {URL_VARIABLE} to the web app's https address, such as https://signs.theflip.museum"
        )
    return str(url)


def fetch_sign_content(transport: httpx.BaseTransport | None = None) -> dict[str, SignContent]:
    """Every machine's sign content from the web app, keyed by asset id."""
    url = content_url()
    api_key = read_api_key(KEY_VARIABLE, "read sign content from the web app")
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        with httpx.Client(transport=transport, timeout=TIMEOUT_SECONDS) as client:
            response = client.get(url, headers=headers).raise_for_status()
        signs = response.json()["signs"]
    except httpx.HTTPError as error:
        raise MachineDataError(f"Could not read sign content from the web app: {error}") from error
    except (KeyError, TypeError, ValueError) as error:
        raise MachineDataError(f"The web app sent unreadable sign content: {error!r}") from error
    return content_by_asset_id(signs)


def content_by_asset_id(signs: object) -> dict[str, SignContent]:
    """Check the web app's signs are what the CLI expects, and key them by asset id."""
    if not isinstance(signs, list):
        raise MachineDataError("The web app's sign content isn't a list")
    content: dict[str, SignContent] = {}
    for sign in signs:
        if not (
            isinstance(sign, dict)
            and all(isinstance(k, str) and isinstance(v, str) for k, v in sign.items())
        ):
            raise MachineDataError(f"The web app sent a sign that isn't all text: {sign!r:.80}")
        asset_id = sign.get("asset_id", "")
        if not asset_id or MAIN_TEXT not in sign:
            raise MachineDataError(
                f"The web app sent a sign without an asset id or main text: {sign!r:.80}"
            )
        if asset_id in content:
            raise MachineDataError(f"The web app sent two signs for {asset_id}")
        content[asset_id] = sign
    return content
