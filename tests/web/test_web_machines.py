import io
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import CommandError, call_command
from django.test import Client
from pypdf import PdfReader
from pytest_django.fixtures import Settings

from signs import content_api
from signs.flipfix import Machine
from signs.machines import SignContent as SignColumns
from signs.problems import MachineDataError, Problem, ProblemKind, RenderError, TemplateCheckError
from signs.sla_fill import fill_template
from signs.web.accounts.models import User
from signs.web.assets.models import Asset
from signs.web.assets.storing import save_asset
from signs.web.machines import importing, listing, views
from signs.web.machines.editing import EditConflictError, save_sign
from signs.web.machines.importing import import_signs
from signs.web.machines.models import FIELD_COLUMNS, SignContent, SignRevision
from signs.web.routing import Capability

REPO = Path(__file__).parents[2]
MACHINE_DATA = REPO / "data" / "machines.csv"
TEMPLATE = REPO / "tests" / "fixtures" / "machine-sign.sla"
LOGO = TEMPLATE.with_name("TheFlip_logo_large_turquoise.png")
TEMPLATE_FOLDER = "machine-signs"
TEMPLATE_ASSET = f"{TEMPLATE_FOLDER}/{TEMPLATE.name}"
BALLYHOO = Machine("M0001", "Ballyhoo", "Museum")
CAROM = Machine("M0002", "Carom", "Storage")
LOST = Machine("M0003", "Lost", "Basement")
SignIn = Callable[..., User]

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def flipfix(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Machine]]:
    """FlipFix's machines, which a test can change, or empty to make FlipFix fail."""
    machines = [BALLYHOO, CAROM, LOST]

    def fetch() -> list[Machine]:
        if not machines:
            raise MachineDataError("Could not read machines from FlipFix")
        return list(machines)

    monkeypatch.setattr(listing, "fetch_machines", fetch)
    cache.clear()
    yield machines
    cache.clear()


@pytest.fixture
def template_set(settings: Settings) -> None:
    """The fixture template and its logo uploaded, and named as the machine template."""
    upload_template()
    settings.SIGNS_MACHINE_TEMPLATE_ASSET = TEMPLATE_ASSET


def upload_template() -> None:
    for fixture in (TEMPLATE, LOGO):
        file = ContentFile(fixture.read_bytes(), name=fixture.name)
        save_asset(f"{TEMPLATE_FOLDER}/{fixture.name}", file, uploaded_by=None)


@pytest.fixture
def rendered(template_set: None, monkeypatch: pytest.MonkeyPatch) -> list[SignColumns]:
    """Each sign content previewed, with Scribus replaced by a stand-in PDF."""
    previewed: list[SignColumns] = []

    def preview_sign(content: SignColumns, template: Path) -> bytes:
        # Copied out of storage, with the logo it links beside it.
        assert template.read_bytes() == TEMPLATE.read_bytes()
        assert (template.parent / LOGO.name).read_bytes() == LOGO.read_bytes()
        previewed.append(content)
        return b"%PDF-1.7 stand-in"

    monkeypatch.setattr(views, "preview_sign", preview_sign)
    return previewed


def failing_preview(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def preview_sign(content: SignColumns, template: Path) -> bytes:
        raise error

    monkeypatch.setattr(views, "preview_sign", preview_sign)


@pytest.fixture
def editor(client: Client, sign_in: SignIn) -> User:
    return sign_in(Capability.EDIT_SIGNS)


def saved(asset_id: str = "M0001", **values: str) -> SignContent:
    save_sign(asset_id, {"title": "Ballyhoo", "main_text": "One", **values}, 0, saved_by=None)
    return SignContent.objects.get(asset_id=asset_id)


def form_data(sign: SignContent | None, **changes: str) -> dict[str, str]:
    """What the edit form posts: the sign as it is, with these changes."""
    columns = sign.columns() if sign else {}
    posted = {field: columns.get(column, "") for field, column in FIELD_COLUMNS.items()}
    return {**posted, "version": str(sign.version if sign else 0), "note": "", **changes}


# ---- The model ----


def test_a_sign_has_every_column_of_the_machine_data() -> None:
    header = MACHINE_DATA.read_text(encoding="utf-8").splitlines()[0].split(",")
    assert set(SignContent(asset_id="M0001").columns()) == set(header)


# ---- Saving ----


def test_saving_a_new_sign_makes_version_one(sign_in: SignIn) -> None:
    user = sign_in()
    revision = save_sign("M0001", {"main_text": "One"}, 0, saved_by=user, note="First")
    assert revision is not None
    assert (revision.number, revision.saved_by, revision.note) == (1, user, "First")
    assert revision.content["MainText"] == "One"
    assert SignContent.objects.get().version == 1


def test_each_save_is_the_next_version_and_keeps_the_last() -> None:
    sign = saved()
    save_sign("M0001", {"main_text": "Two"}, sign.version, saved_by=None)
    assert [r.content["MainText"] for r in SignRevision.objects.all()] == ["Two", "One"]
    assert SignContent.objects.get().version == 2


def test_a_save_from_an_old_version_is_refused_and_changes_nothing() -> None:
    saved()
    save_sign("M0001", {"main_text": "Theirs"}, 1, saved_by=None)
    with pytest.raises(EditConflictError) as raised:
        save_sign("M0001", {"main_text": "Mine"}, 1, saved_by=None)
    assert raised.value.current.main_text == "Theirs"
    assert SignContent.objects.get().main_text == "Theirs"
    assert SignRevision.objects.count() == 2


def test_creating_a_sign_someone_else_just_created_is_refused() -> None:
    saved()
    with pytest.raises(EditConflictError):
        save_sign("M0001", {"main_text": "Mine"}, 0, saved_by=None)


def test_a_save_that_changes_nothing_makes_no_version() -> None:
    sign = saved()
    assert save_sign("M0001", {"main_text": "One"}, sign.version, saved_by=None) is None
    assert SignRevision.objects.count() == 1


def test_only_sign_fields_can_be_saved() -> None:
    with pytest.raises(ValueError, match="version"):
        save_sign("M0001", {"version": "9"}, 0, saved_by=None)


# ---- Importing ----


def write_csv(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "machines.csv"
    path.write_text(text, encoding="utf-8")
    return path


def test_import_saves_each_row_as_a_version(tmp_path: Path) -> None:
    path = write_csv(
        tmp_path, 'asset_id,Title,MainText\nM0001,Ballyhoo,"One\n\nTwo"\nM0002,Carom,\n'
    )
    result = import_signs(path)
    assert result.saved == ["M0001", "M0002"]
    revision = SignRevision.objects.get(sign__asset_id="M0001")
    assert (revision.number, revision.saved_by, revision.note) == (
        1,
        None,
        "Imported from machines.csv",
    )
    assert revision.content["MainText"] == "One\n\nTwo"


def test_import_will_not_overwrite_signs_unless_told_to(tmp_path: Path) -> None:
    saved(main_text="Edited on the web")
    path = write_csv(tmp_path, "asset_id,MainText\nM0001,From the CSV\nM0002,New\n")
    with pytest.raises(MachineDataError, match="--replace.*M0001"):
        import_signs(path)
    assert SignContent.objects.get().main_text == "Edited on the web"

    import_signs(path, replace=True)
    assert SignContent.objects.get(asset_id="M0001").main_text == "From the CSV"
    assert SignContent.objects.get(asset_id="M0001").version == 2


def test_import_refuses_columns_it_would_lose(tmp_path: Path) -> None:
    path = write_csv(tmp_path, "asset_id,MainText,Colour\nM0001,One,Red\n")
    with pytest.raises(MachineDataError, match="Colour"):
        import_signs(path)
    assert not SignContent.objects.exists()


def test_import_reports_content_that_would_not_print(tmp_path: Path) -> None:
    path = write_csv(tmp_path, "asset_id,MainText,Info1\nM0001,*Odd,Someone\n")
    result = import_signs(path)
    assert result.saved == ["M0001"]
    assert result.problems == {
        "M0001": ["Unmatched markup in main text: *Odd", "Info1 has no heading"]
    }


def test_imported_machine_data_fills_a_template(tmp_path: Path) -> None:
    import_signs(MACHINE_DATA)
    sign = SignContent.objects.get(asset_id="M0001")
    fill_template(TEMPLATE, sign.columns(), tmp_path / "filled.sla")
    assert "Ballyhoo" in (tmp_path / "filled.sla").read_text()


def test_an_edit_racing_an_import_stops_the_whole_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def edited_meanwhile(asset_id: str, *args: object, **kwargs: object) -> None:
        raise EditConflictError(SignContent(asset_id=asset_id))

    monkeypatch.setattr(importing, "save_sign", edited_meanwhile)
    path = write_csv(tmp_path, "asset_id,MainText\nM0001,One\n")
    with pytest.raises(MachineDataError, match="nothing was imported"):
        import_signs(path)


def test_import_command_reports_failure_as_a_command_error(tmp_path: Path) -> None:
    path = write_csv(tmp_path, "asset_id,MainText,Colour\nM0001,One,Red\n")
    with pytest.raises(CommandError, match="Colour"):
        call_command("import_machines", str(path))


# ---- The list ----


def test_list_groups_machines_by_where_they_are(client: Client, editor: User) -> None:
    saved("M0001")
    saved("M0009", title="Typo")
    response = client.get("/machines/")
    groups = {g.title: [r.asset_id for r in g.rows] for g in response.context["machines"].groups}
    assert groups == {
        "On the floor": ["M0001"],
        "Off the floor": ["M0002"],
        "Somewhere FlipFix doesn't say": ["M0003"],
        "Not in FlipFix": ["M0009"],
    }


def test_list_says_why_each_sign_is_not_ready(client: Client, editor: User) -> None:
    saved("M0001", main_text="[To come]")
    saved("M0002", main_text="Odd *markup")
    rows = {
        row.asset_id: row.not_ready
        for group in client.get("/machines/").context["machines"].groups
        for row in group.rows
    }
    assert rows == {
        "M0001": "placeholder main text: [To come]",
        "M0002": "Unmatched markup in main text: *markup",
        "M0003": "no sign yet",
    }


def test_list_still_shows_signs_when_flipfix_fails(
    client: Client, editor: User, flipfix: list[Machine]
) -> None:
    saved("M0001")
    flipfix.clear()
    response = client.get("/machines/")
    assert "couldn't be reached" in response.content.decode()
    assert [r.asset_id for r in response.context["machines"].groups[0].rows] == ["M0001"]


def test_signs_need_the_edit_signs_capability(client: Client, sign_in: SignIn) -> None:
    sign_in(Capability.PRINT_PASSES)
    assert client.get("/machines/").status_code == 403
    assert client.get("/machines/M0001/").status_code == 403
    assert client.post("/machines/M0001/sign.pdf").status_code == 403


# ---- Editing ----


def test_editing_saves_a_version_by_the_editor(client: Client, editor: User) -> None:
    sign = saved()
    data = form_data(sign, main_text="New *words*", note="Reworded")
    response = client.post("/machines/M0001/", data)
    assert response.status_code == 302
    assert response["Location"] == "/machines/M0001/"
    revision = SignRevision.objects.first()
    assert revision is not None
    assert (revision.number, revision.saved_by, revision.note) == (2, editor, "Reworded")
    assert revision.content["MainText"] == "New *words*"


def test_a_machine_without_a_sign_starts_with_its_flipfix_name(
    client: Client, editor: User
) -> None:
    response = client.get("/machines/M0002/")
    assert response.context["form"]["title"].value() == "Carom"
    client.post("/machines/M0002/", form_data(None, title="Carom", main_text="Words"))
    assert SignContent.objects.get(asset_id="M0002").version == 1


def test_a_machine_flipfix_does_not_know_has_no_sign_to_edit(client: Client, editor: User) -> None:
    assert client.get("/machines/M0404/").status_code == 404


def test_line_breaks_from_a_browser_are_saved_plainly(client: Client, editor: User) -> None:
    client.post("/machines/M0001/", form_data(saved(), main_text="One\r\n\r\nTwo"))
    assert SignContent.objects.get().main_text == "One\n\nTwo"


@pytest.mark.parametrize(
    ("changes", "field", "message"),
    [
        ({"main_text": "Odd *markup"}, "main_text", "Unmatched markup"),
        ({"main_text": "One\nTwo"}, "main_text", "blank line between paragraphs"),
        ({"heading1": "", "info1": "Someone"}, "heading1", "Info1 has no heading"),
    ],
)
def test_content_that_would_not_print_is_not_saved(
    client: Client, editor: User, changes: dict[str, str], field: str, message: str
) -> None:
    sign = saved()
    response = client.post("/machines/M0001/", form_data(sign, **changes))
    assert response.status_code == 200
    assert message in " ".join(response.context["form"].errors[field])
    assert SignContent.objects.get().version == 1


def test_a_form_sent_back_unsaved_warns_before_it_is_left(client: Client, editor: User) -> None:
    sign = saved()
    opened = client.get("/machines/M0001/").content.decode()
    refused = client.post("/machines/M0001/", form_data(sign, main_text="*open")).content.decode()
    assert 'data-unsaved-warning=""' in opened
    assert 'data-unsaved-warning="unsaved"' in refused


def test_a_save_over_someone_elses_shows_what_they_changed(client: Client, editor: User) -> None:
    sign = saved()
    opened = form_data(sign, main_text="Mine")
    save_sign("M0001", {"title": "Ballyhoo!", "main_text": "Theirs"}, 1, saved_by=None)

    response = client.post("/machines/M0001/", opened)

    assert response.status_code == 200
    assert response.context["conflict"] == [("Title", "Ballyhoo!"), ("Main text", "Theirs")]
    assert SignContent.objects.get().main_text == "Theirs"
    # The form now carries their version, so saving again overwrites it knowingly.
    assert response.context["form"]["version"].value() == "2"
    assert response.context["form"]["main_text"].value() == "Mine"


def test_a_refused_save_says_so_even_when_their_change_was_undone(
    client: Client, editor: User
) -> None:
    sign = saved()
    opened = form_data(sign, main_text="Mine")
    save_sign("M0001", {"main_text": "Theirs"}, 1, saved_by=None)
    save_sign("M0001", {"main_text": "One"}, 2, saved_by=None)

    response = client.post("/machines/M0001/", opened)

    assert response.context["conflict"] == []
    assert "Someone else saved this sign" in response.content.decode()
    assert SignContent.objects.get().main_text == "One"


def test_an_earlier_version_can_be_restored_through_the_form(client: Client, editor: User) -> None:
    saved()
    save_sign("M0001", {"main_text": "Two"}, 1, saved_by=None)
    response = client.get("/machines/M0001/?revision=1")
    form = response.context["form"]
    assert form["main_text"].value() == "One"
    assert form["version"].value() == 2
    client.post("/machines/M0001/", form_data(SignContent.objects.get(), main_text="One"))
    assert SignContent.objects.get().version == 3


@pytest.mark.parametrize("number", ["7", "abc", "-1", "²", "1" * 5000])
def test_restoring_a_version_that_does_not_exist_is_not_found(
    client: Client, editor: User, number: str
) -> None:
    saved()
    assert client.get("/machines/M0001/", {"revision": number}).status_code == 404


# ---- Preview ----


def test_preview_shows_styles_and_escapes_html(client: Client, editor: User) -> None:
    response = client.post(
        "/machines/M0001/preview/", {"main_text": "*a* **b** ***c***\n\n<b>d</b>"}
    )
    html = response.content.decode()
    assert "<em>a</em>" in html
    assert "<strong>b</strong>" in html
    assert "<strong><em>c</em></strong>" in html
    assert "&lt;b&gt;d&lt;/b&gt;" in html


def test_preview_says_what_is_wrong_with_the_markup(client: Client, editor: User) -> None:
    response = client.post("/machines/M0001/preview/", {"main_text": "*a"})
    assert "Unmatched markup" in response.content.decode()


# ---- PDF preview ----


def test_the_pdf_preview_renders_the_form_as_it_is_without_saving(
    client: Client, editor: User, rendered: list[SignColumns]
) -> None:
    sign = saved()
    response = client.post("/machines/M0001/sign.pdf", form_data(sign, main_text="Unsaved"))

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == 'inline; filename="M0001.pdf"'
    assert response["Cache-Control"] == "no-store"
    assert response.content == b"%PDF-1.7 stand-in"
    assert rendered == [{**sign.columns(), "MainText": "Unsaved"}]
    assert SignContent.objects.get().version == 1


def test_a_machine_without_a_sign_yet_can_be_previewed(
    client: Client, editor: User, rendered: list[SignColumns]
) -> None:
    response = client.post("/machines/M0002/sign.pdf", form_data(None, main_text="New"))
    assert response.status_code == 200
    assert rendered[0]["asset_id"] == "M0002"


def test_content_that_would_not_print_is_listed_instead_of_rendered(
    client: Client, editor: User, rendered: list[SignColumns]
) -> None:
    response = client.post("/machines/M0001/sign.pdf", form_data(saved(), main_text="*open"))
    assert response.status_code == 422
    assert "Main text" in response.content.decode()
    assert rendered == []


@pytest.mark.parametrize(
    ("problem", "advice"),
    [
        (Problem(ProblemKind.OVERFLOW, "Page 1: text cut off"), ""),
        (Problem(ProblemKind.FONT, "Font not available: Arial"), "Install missing fonts"),
    ],
)
@pytest.mark.usefixtures("template_set")
def test_a_sign_that_fails_its_checks_says_why(
    client: Client,
    editor: User,
    monkeypatch: pytest.MonkeyPatch,
    problem: Problem,
    advice: str,
) -> None:
    failing_preview(monkeypatch, TemplateCheckError([problem]))
    response = client.post("/machines/M0001/sign.pdf", form_data(saved()))
    assert response.status_code == 422
    assert problem.message in response.content.decode()
    assert advice in response.content.decode()


@pytest.mark.usefixtures("template_set")
def test_a_failure_the_editor_cannot_fix_is_logged_not_shown(
    client: Client,
    editor: User,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    failing_preview(monkeypatch, RenderError("Scribus failed at /srv/templates/sign.sla"))
    response = client.post("/machines/M0001/sign.pdf", form_data(saved()))
    assert response.status_code == 500
    assert "/srv/templates" not in response.content.decode()
    assert "Scribus failed" in caplog.text


@pytest.mark.usefixtures("template_set")
def test_a_template_missing_from_storage_is_logged_not_shown(
    client: Client, editor: User, caplog: pytest.LogCaptureFixture
) -> None:
    default_storage.delete(Asset.objects.get(path=TEMPLATE_ASSET).stored_name)
    response = client.post("/machines/M0001/sign.pdf", form_data(saved()))
    assert response.status_code == 500
    assert "Couldn't read" in caplog.text


def test_an_odd_asset_id_gets_a_plain_file_name(
    client: Client, editor: User, rendered: list[SignColumns]
) -> None:
    response = client.post('/machines/M"1;x/sign.pdf', form_data(None))
    assert response["Content-Disposition"] == 'inline; filename="sign.pdf"'


@pytest.mark.integration
@pytest.mark.usefixtures("template_set")
def test_the_pdf_preview_is_the_sign_scribus_renders(client: Client, editor: User) -> None:
    sign = saved(manufacturer="Bally", address="Chicago", month="Jan", year="1932")
    response = client.post(
        "/machines/M0001/sign.pdf", form_data(sign, produced="50,000", ownership="Museum")
    )
    assert response.status_code == 200, response.content.decode(errors="replace")
    text = PdfReader(io.BytesIO(response.content)).pages[0].extract_text()
    assert "Ballyhoo" in text
    assert "50,000" in text


def test_the_edit_page_offers_a_pdf_preview_only_once_the_template_is_uploaded(
    client: Client, editor: User, settings: Settings
) -> None:
    saved()
    assert "Preview PDF" not in client.get("/machines/M0001/").content.decode()
    settings.SIGNS_MACHINE_TEMPLATE_ASSET = TEMPLATE_ASSET
    assert "Preview PDF" not in client.get("/machines/M0001/").content.decode()
    upload_template()
    assert "Preview PDF" in client.get("/machines/M0001/").content.decode()


def test_without_a_template_the_pdf_preview_says_it_is_not_set_up(
    client: Client, editor: User
) -> None:
    response = client.post("/machines/M0001/sign.pdf", form_data(saved()))
    assert response.status_code == 503
    assert "SIGNS_MACHINE_TEMPLATE_ASSET" in response.content.decode()


# ---- History ----


def test_history_lists_versions_and_what_each_changed(client: Client, editor: User) -> None:
    saved()
    save_sign("M0001", {"main_text": "Two"}, 1, saved_by=editor, note="Reworded")
    response = client.get("/machines/M0001/history/")
    changes = [(r.number, labels) for r, labels in response.context["changes"]]
    assert changes == [(2, ["Main text"]), (1, ["Title", "Main text"])]
    assert "Reworded" in response.content.decode()


def test_a_version_can_be_viewed(client: Client, editor: User) -> None:
    saved()
    save_sign("M0001", {"main_text": "Two"}, 1, saved_by=None)
    response = client.get("/machines/M0001/history/1/")
    assert ("Main text", "One") in response.context["fields"]
    assert not response.context["is_current"]
    assert "?revision=1" in response.content.decode()


# ---- The API ----


def test_api_gives_the_cli_every_sign_by_column(
    client: Client, web_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    sign = saved(main_text="One *two*")
    token = web_settings.SIGNS_API_TOKEN
    response = client.get("/api/v1/sign-content/", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200

    monkeypatch.setenv(content_api.URL_VARIABLE, "https://signs.test")
    monkeypatch.setenv(content_api.KEY_VARIABLE, token)
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=response.content))
    assert content_api.fetch_sign_content(transport) == {"M0001": sign.columns()}


def test_api_needs_the_service_token(client: Client, editor: User) -> None:
    assert client.get("/api/v1/sign-content/").status_code == 401


@pytest.mark.parametrize("number", ["abc", "-1", ""])
def test_restoring_a_version_that_is_not_a_number_is_not_found(
    client: Client, editor: User, number: str
) -> None:
    saved()
    assert client.get(f"/machines/M0001/?revision={number}").status_code == 404


def test_starting_a_sign_while_flipfix_is_down_says_so(
    client: Client, editor: User, flipfix: list[Machine]
) -> None:
    flipfix.clear()
    response = client.get("/machines/M0002/")
    assert response.status_code == 503
    assert "FlipFix" in response.content.decode()


def test_an_existing_sign_can_be_edited_while_flipfix_is_down(
    client: Client, editor: User, flipfix: list[Machine]
) -> None:
    saved()
    flipfix.clear()
    assert client.get("/machines/M0001/").status_code == 200
