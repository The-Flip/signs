import html
import os
import re
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

import pytest
from botocore.exceptions import EndpointConnectionError
from django.core.files import File
from django.core.files.base import ContentFile
from django.core.files.storage import InMemoryStorage
from django.core.management import CommandError, call_command
from django.http.response import HttpResponseBase
from django.test import Client
from django.utils import timezone
from pypdf import PdfWriter
from pytest_django.fixtures import Settings

from signs import passes
from signs.passes import AVERY_16431, Bounds, expiry_for, slot_id
from signs.problems import PassDataError, RenderError
from signs.serials import Ledger, PassRun
from signs.tools import run_tool
from signs.web.accounts.models import User
from signs.web.accounts.session import SIGNED_IN_AT_KEY
from signs.web.assets.storing import save_asset
from signs.web.passes.counting import DatabaseCounter, import_ledger, read_ledger
from signs.web.passes.forms import MAX_SHEETS
from signs.web.passes.models import LoggedRun, PassCounter
from signs.web.routing import Capability

TEMPLATE = Path(__file__).parents[1] / "fixtures" / "pass.svg"
TEMPLATE_ASSET = "passes/pass.svg"
PASS_BOUNDS = Bounds(12, 12, 181.4, 347.1)
SignIn = Callable[..., User]

pytestmark = pytest.mark.django_db


@pytest.fixture
def printer(sign_in: SignIn) -> User:
    return sign_in(Capability.PRINT_PASSES)


@pytest.fixture
def template_set(settings: Settings) -> None:
    file = ContentFile(TEMPLATE.read_bytes(), name=TEMPLATE.name)
    save_asset(TEMPLATE_ASSET, file, uploaded_by=None)
    settings.SIGNS_PASS_TEMPLATE_ASSET = TEMPLATE_ASSET


@pytest.fixture
def rendered(template_set: None, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each sheet rendered to a blank page, with Inkscape measuring every pass in its ticket."""
    sheets: list[str] = []

    def render(source: Path, dest: Path) -> None:
        sheets.append(source.read_text())
        writer = PdfWriter()
        writer.add_blank_page(100, 100)
        writer.write(dest)

    measured = {
        slot_id(slot): PASS_BOUNDS._replace(x=PASS_BOUNDS.x + x, y=PASS_BOUNDS.y + y)
        for slot, (x, y) in enumerate(AVERY_16431.offsets(), start=1)
    }
    monkeypatch.setattr(passes, "render", render)
    monkeypatch.setattr(passes, "measure_objects", lambda *_: measured)
    return sheets


def text_of(response: HttpResponseBase) -> str:
    return html.unescape(response.getvalue().decode())


def counter_at(next_serial: int) -> PassCounter:
    return PassCounter.objects.create(next_serial=next_serial)


def logged(first: int, last: int, expires: date = date(2027, 12, 31)) -> LoggedRun:
    return LoggedRun.objects.create(
        first=first, last=last, expires=expires, recipient="Front desk", printed_at=timezone.now()
    )


def order(**changes: object) -> dict[str, object]:
    return {"sheets": 1, "recipient": "Front desk", "message": "", "expires": "", **changes}


# ---- The counter ----


def test_the_counter_reads_back_its_next_serial_and_runs() -> None:
    counter_at(57)
    logged(33, 40)
    logged(41, 48)
    ledger = read_ledger()
    assert ledger.next_serial == 57
    assert [run.serials for run in ledger.runs] == [range(33, 41), range(41, 49)]


def test_without_a_counter_nothing_starts_again_from_one() -> None:
    with pytest.raises(PassDataError, match="starting again would reissue their serials"):
        read_ledger()


def test_reserving_logs_the_run_as_the_printers_and_advances_the_counter(printer: User) -> None:
    counter_at(101)
    counter = DatabaseCounter(printer)
    run = PassRun(range(101, 109), date(2027, 12, 31), "Front desk", timezone.now())
    counter.reserve(run, counter.read())
    assert PassCounter.objects.get().next_serial == 109
    assert counter.logged_run is not None
    assert (counter.logged_run.first, counter.logged_run.printed_by) == (101, printer)


def test_a_counter_behind_its_logged_runs_prints_nothing() -> None:
    counter_at(50)
    logged(33, 56)
    with pytest.raises(PassDataError, match="serials up to 56 are logged"):
        read_ledger()


def test_reserving_after_another_run_is_refused(printer: User) -> None:
    counter_at(101)
    counter = DatabaseCounter(printer)
    read_at_start = counter.read()
    logged(101, 108)  # Another run, which took these serials meanwhile.
    PassCounter.objects.update(next_serial=109)
    run = PassRun(range(101, 109), date(2027, 12, 31), "Front desk", timezone.now())
    with pytest.raises(PassDataError, match="changed during this run"):
        counter.reserve(run, read_at_start)
    assert counter.logged_run is None
    assert PassCounter.objects.get().next_serial == 109
    assert LoggedRun.objects.count() == 1


# ---- Importing the CLI's counter ----


def write_counter_file(tmp_path: Path) -> Path:
    path = tmp_path / "passes.toml"
    path.write_text(
        "next_serial = 57\n\n[[runs]]\nfirst = 33\nlast = 56\nexpires = 2027-12-31\n"
        'for = "william"\nprinted_at = 2026-12-07T21:17:32-06:00\nmessage = "First run"\n'
    )
    return path


def test_importing_keeps_a_recipient_of_any_length(tmp_path: Path) -> None:
    long = "Sponsor " * 40
    ledger = Ledger(9, (PassRun(range(1, 9), date(2027, 12, 31), long, timezone.now()),))
    import_ledger(ledger)
    assert LoggedRun.objects.get().recipient == long


def test_importing_keeps_the_next_serial_and_every_run(tmp_path: Path) -> None:
    call_command("import_pass_counter", str(write_counter_file(tmp_path)))
    assert PassCounter.objects.get().next_serial == 57
    run = LoggedRun.objects.get()
    assert (run.first, run.last, run.recipient, run.message) == (33, 56, "william", "First run")
    assert run.printed_by is None


def test_a_second_import_is_refused_and_changes_nothing(tmp_path: Path) -> None:
    counter_at(101)
    with pytest.raises(CommandError, match="already a serial counter"):
        call_command("import_pass_counter", str(write_counter_file(tmp_path)))
    assert PassCounter.objects.get().next_serial == 101
    assert not LoggedRun.objects.exists()


def test_an_import_racing_another_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    counter_at(101)
    # As if the other import committed between this one's check and its insert.
    monkeypatch.setattr(PassCounter.objects, "exists", lambda: False)
    with pytest.raises(PassDataError, match="already a serial counter"):
        import_ledger(Ledger(57))
    assert PassCounter.objects.get().next_serial == 101


def test_an_unreadable_counter_file_is_a_command_error(tmp_path: Path) -> None:
    with pytest.raises(CommandError, match="Can't read serial counter"):
        call_command("import_pass_counter", str(tmp_path / "absent.toml"))


def test_importing_an_empty_ledger_starts_the_counter() -> None:
    import_ledger(Ledger(1))
    assert PassCounter.objects.get().next_serial == 1


# ---- The page ----


def test_the_page_shows_the_next_serial_and_every_run(client: Client, printer: User) -> None:
    counter_at(57)
    logged(33, 56)
    page = client.get("/passes/").content.decode()
    assert "The next serial is 000057" in page
    assert "000033 to 000056" in page
    assert "Imported from the CLI" in page


def test_the_page_says_when_there_is_no_counter_or_template(client: Client, printer: User) -> None:
    page = client.get("/passes/").content.decode()
    assert "no serial counter yet" in page
    assert "no pass template yet" in page


def test_the_home_page_offers_passes_to_printers(client: Client, printer: User) -> None:
    assert 'href="/passes/"' in client.get("/").content.decode()


def test_passes_are_only_for_printers(client: Client, sign_in: SignIn) -> None:
    sign_in(Capability.EDIT_SIGNS, Capability.MANAGE_ASSETS)
    assert client.get("/passes/").status_code == 403
    assert 'href="/passes/"' not in client.get("/").content.decode()


def test_a_reprint_starts_from_the_run_it_replaces(client: Client, printer: User) -> None:
    counter_at(57)
    run = logged(33, 56)
    response = client.get("/passes/", {"reprint": run.pk})
    assert response.context["reprinting"]
    assert response.context["form"].initial == {
        "first": 33,
        "sheets": 3,
        "recipient": "Front desk",
        "message": "Reprint of 000033 to 000056",
        "reprint": True,
    }


@pytest.mark.parametrize("run", ["999", "first"])
def test_a_reprint_of_no_run_is_not_found(client: Client, printer: User, run: str) -> None:
    assert client.get("/passes/", {"reprint": run}).status_code == 404


# ---- Printing ----


def test_printing_logs_the_run_and_keeps_its_pdf(
    client: Client, printer: User, rendered: list[str]
) -> None:
    counter_at(57)
    response = client.post("/passes/print/", order(sheets=2, message="Raffle"))
    assert response.status_code == 302
    run = LoggedRun.objects.get()
    assert (run.first, run.last, run.message, run.reprint) == (57, 72, "Raffle", False)
    assert run.printed_by == printer
    assert run.expires == expiry_for(timezone.localdate())
    assert PassCounter.objects.get().next_serial == 73
    assert len(rendered) == 2
    page = client.get(response["Location"]).content.decode()
    assert "Printed 16 passes, 000057 to 000072." in page
    pdf = client.get(f"/passes/runs/{run.pk}/passes.pdf")
    assert pdf["Content-Type"] == "application/pdf"
    assert pdf.getvalue().startswith(b"%PDF")


def test_a_reprint_keeps_the_counter_and_its_passes_date(
    client: Client, printer: User, rendered: list[str]
) -> None:
    counter_at(57)
    logged(33, 56, expires=date(2027, 12, 31))
    response = client.post("/passes/print/", order(first=41, reprint="on"))
    assert response.status_code == 302
    reprint = LoggedRun.objects.get(reprint=True)
    assert (reprint.first, reprint.last, reprint.expires) == (41, 48, date(2027, 12, 31))
    assert PassCounter.objects.get().next_serial == 57


def test_a_reprint_without_its_first_serial_is_refused_not_printed_anew(
    client: Client, printer: User, rendered: list[str]
) -> None:
    counter_at(57)
    logged(33, 56)
    response = client.post("/passes/print/", order(reprint="on"))
    assert response.status_code == 400
    assert response.context["reprinting"]
    assert "Say which serial the reprint starts from" in text_of(response)
    assert rendered == []
    assert LoggedRun.objects.count() == 1


def test_a_new_run_ignores_a_first_serial(
    client: Client, printer: User, rendered: list[str]
) -> None:
    counter_at(57)
    logged(33, 56)
    client.post("/passes/print/", order(first=33))
    new = LoggedRun.objects.get(first=57)
    assert not new.reprint


def test_runs_are_read_in_the_order_they_were_logged() -> None:
    counter_at(73)
    later_request = logged(57, 64)
    earlier_request = logged(65, 72)
    earlier_request.printed_at = later_request.printed_at - timedelta(minutes=1)
    earlier_request.save()
    assert [run.serials[0] for run in read_ledger().runs] == [57, 65]


def test_a_reprint_of_serials_not_yet_printed_is_refused(
    client: Client, printer: User, rendered: list[str]
) -> None:
    counter_at(57)
    response = client.post("/passes/print/", order(first=57, reprint="on", expires="2027-12-31"))
    assert response.status_code == 400
    assert "haven't been printed yet" in text_of(response)
    assert rendered == []
    assert not LoggedRun.objects.exists()


def test_without_a_counter_nothing_prints(
    client: Client, printer: User, rendered: list[str]
) -> None:
    response = client.post("/passes/print/", order())
    assert response.status_code == 400
    assert "import their counter" in response.content.decode()
    assert rendered == []


def test_without_a_template_nothing_prints(client: Client, printer: User) -> None:
    counter_at(57)
    response = client.post("/passes/print/", order())
    assert response.status_code == 503
    assert not LoggedRun.objects.exists()


@pytest.mark.parametrize(
    "posted",
    [{"sheets": MAX_SHEETS + 1}, {"sheets": 0}, {"recipient": " "}, {"expires": "2027-13-45"}],
    ids=["too many sheets", "no sheets", "for nobody", "not a date"],
)
def test_an_order_that_cannot_print_is_refused(
    client: Client, printer: User, rendered: list[str], posted: dict[str, object]
) -> None:
    counter_at(57)
    assert client.post("/passes/print/", order(**posted)).status_code == 400
    assert rendered == []


def test_template_problems_are_listed_and_use_no_serials(
    client: Client, printer: User, rendered: list[str], tmp_path: Path
) -> None:
    broken = TEMPLATE.read_text().replace(' inkscape:label="expires"', "")
    save_asset(TEMPLATE_ASSET, ContentFile(broken.encode(), name="pass.svg"), uploaded_by=None)
    counter_at(57)
    response = client.post("/passes/print/", order())
    assert response.status_code == 422
    assert 'labeled "expires"' in text_of(response)
    assert PassCounter.objects.get().next_serial == 57


class RefusesWrites(InMemoryStorage):
    def _save(self, name: str, content: File[bytes]) -> str:
        raise EndpointConnectionError(endpoint_url="https://storage.example.org")


def test_a_pdf_storage_will_not_keep_is_handed_over_at_once(
    client: Client,
    printer: User,
    rendered: list[str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    counter_at(57)
    monkeypatch.setattr(LoggedRun._meta.get_field("pdf"), "storage", RefusesWrites())
    response = client.post("/passes/print/", order())
    assert response.status_code == 200
    assert response["Content-Disposition"] == 'attachment; filename="passes-000057-000064.pdf"'
    assert response.content.startswith(b"%PDF")
    assert not LoggedRun.objects.get().pdf
    assert "Couldn't keep the PDF" in caplog.text


def test_a_stale_sign_in_comes_back_from_flipfix_to_the_page(client: Client, printer: User) -> None:
    session = client.session
    session[SIGNED_IN_AT_KEY] = (timezone.now() - timedelta(hours=13)).isoformat()
    session.save()
    response = client.post("/passes/print/", order())
    assert response["Location"] == "/login/?next=/passes/print/"
    sign_in_again = client.session
    sign_in_again[SIGNED_IN_AT_KEY] = timezone.now().isoformat()
    sign_in_again.save()
    assert client.get("/passes/print/")["Location"] == "/passes/"


def test_a_pdf_lost_after_its_serials_were_used_says_to_reprint_them(
    client: Client, printer: User, rendered: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def publish(staged: Path, dest: Path) -> None:
        raise RenderError(f"Could not write {dest}: No space left on device")

    monkeypatch.setattr(passes, "publish", publish)
    counter_at(57)
    response = client.post("/passes/print/", order())
    assert response.status_code == 500
    assert "Serials 000057 to 000064 were used" in text_of(response)
    assert LoggedRun.objects.get().first == 57


def test_a_run_without_a_kept_pdf_has_none_to_download(client: Client, printer: User) -> None:
    run = logged(33, 56)
    assert client.get(f"/passes/runs/{run.pk}/passes.pdf").status_code == 404


@pytest.mark.integration
def test_passes_print_with_inkscape(
    client: Client, printer: User, template_set: None, tmp_path: Path
) -> None:
    counter_at(57)
    response = client.post("/passes/print/", order())
    assert response.status_code == 302, response.content.decode()
    run = LoggedRun.objects.get()
    pdf = tmp_path / "passes.pdf"
    pdf.write_bytes(client.get(f"/passes/runs/{run.pk}/passes.pdf").getvalue())
    text = run_tool(["pdftotext", str(pdf), "-"], os.environ).output
    assert sorted(re.findall(r"\b\d{6}\b", text)) == sorted(
        2 * [f"{serial:06d}" for serial in range(57, 65)]
    )
