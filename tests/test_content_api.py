import secrets
from pathlib import Path

import httpx
import pytest

from signs.content_api import (
    CONTENT_PATH,
    KEY_VARIABLE,
    URL_VARIABLE,
    fetch_sign_content,
    read_sign_content,
)
from signs.problems import MachineDataError

SIGN = {"asset_id": "M0001", "Title": "Ballyhoo", "MainText": "One"}


@pytest.fixture
def api_key(monkeypatch: pytest.MonkeyPatch) -> str:
    key = secrets.token_hex(16)
    monkeypatch.setenv(KEY_VARIABLE, key)
    monkeypatch.setenv(URL_VARIABLE, "https://signs.test/")
    return key


def answering(body: object, status: int = 200) -> httpx.MockTransport:
    return httpx.MockTransport(lambda _: httpx.Response(status, json=body))


def test_fetches_content_by_asset_id_with_the_key(api_key: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"https://signs.test{CONTENT_PATH}"
        assert request.headers["Authorization"] == f"Bearer {api_key}"
        return httpx.Response(200, json={"signs": [SIGN]})

    assert fetch_sign_content(httpx.MockTransport(handler)) == {"M0001": SIGN}


@pytest.mark.parametrize("variable", [URL_VARIABLE, KEY_VARIABLE])
@pytest.mark.usefixtures("api_key")
def test_says_what_to_set(monkeypatch: pytest.MonkeyPatch, variable: str) -> None:
    monkeypatch.delenv(variable)
    with pytest.raises(MachineDataError, match=f"Set {variable}"):
        fetch_sign_content(answering({"signs": []}))


@pytest.mark.usefixtures("api_key")
def test_a_refused_key_gives_a_clear_error() -> None:
    with pytest.raises(MachineDataError, match="401"):
        fetch_sign_content(answering({"error": "no"}, status=401))


@pytest.mark.usefixtures("api_key")
@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({}, "unreadable"),
        ({"signs": {}}, "isn't a list"),
        ({"signs": [{"asset_id": "M0001", "MainText": 3}]}, "isn't all text"),
        ({"signs": [{"Title": "Ballyhoo", "MainText": ""}]}, "without an asset id"),
        ({"signs": [{"asset_id": "M0001"}]}, "without an asset id or main text"),
        ({"signs": [SIGN, SIGN]}, "two signs for M0001"),
    ],
)
def test_content_the_cli_cannot_use_is_refused(body: object, message: str) -> None:
    with pytest.raises(MachineDataError, match=message):
        fetch_sign_content(answering(body))


def test_a_csv_can_still_be_read_instead(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(URL_VARIABLE, raising=False)
    path = tmp_path / "machines.csv"
    path.write_text("asset_id,MainText\nM0001,One\n")
    assert read_sign_content(path) == {"M0001": {"asset_id": "M0001", "MainText": "One"}}


@pytest.mark.parametrize("url", ["http://signs.example", "ftp://signs.example", "signs.example"])
@pytest.mark.usefixtures("api_key")
def test_the_token_is_never_sent_in_the_clear_to_another_computer(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv(URL_VARIABLE, url)
    with pytest.raises(MachineDataError, match="https"):
        fetch_sign_content(answering({"signs": []}))


@pytest.mark.parametrize("url", ["https://[::1", "https://signs.test:bad"])
@pytest.mark.usefixtures("api_key")
def test_an_address_that_is_not_one_says_what_to_set(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv(URL_VARIABLE, url)
    with pytest.raises(MachineDataError, match=URL_VARIABLE):
        fetch_sign_content(answering({"signs": []}))


@pytest.mark.parametrize("url", ["http://localhost:8000", "http://127.0.0.1:8000/"])
@pytest.mark.usefixtures("api_key")
def test_a_development_server_on_this_computer_may_use_http(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv(URL_VARIABLE, url)
    assert fetch_sign_content(answering({"signs": [SIGN]})) == {"M0001": SIGN}
