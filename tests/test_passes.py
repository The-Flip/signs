"""Laying out passes and running a print, with the slow Inkscape steps replaced."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from defusedxml import ElementTree
from pypdf import PdfReader, PdfWriter

from signs import passes
from signs.passes import (
    AVERY_16431,
    EXPIRES_LABEL,
    SERIAL_LABEL,
    Bounds,
    PassOrder,
    check_expiry,
    check_page,
    check_references,
    check_serial,
    check_slots,
    describe_passes,
    expiry_for,
    format_expiry,
    impose_sheet,
    parse_measurements,
    pass_artwork,
    print_passes,
    set_expiry,
    slot_id,
)
from signs.problems import PassDataError, Problem, ProblemKind, RenderError, TemplateCheckError
from signs.serials import Ledger, PassRun, read_ledger, write_ledger
from signs.svg import INKSCAPE_LABEL, XLINK_HREF, local_name, parse_svg

if TYPE_CHECKING:
    from xml.etree.ElementTree import Element

TEMPLATE = Path(__file__).parent / "fixtures" / "pass.svg"
SERIALS = [f"00010{slot}" for slot in range(1, 9)]
EXPIRES = "01/31/2028"
NOW = datetime(2027, 1, 15, 14, 30, tzinfo=UTC)
# Where the fixture's pass sits in its ticket
PASS_BOUNDS = Bounds(12, 12, 181.4, 347.1)


def edited_copy(directory: Path, *edits: tuple[str, str]) -> Path:
    """Copy the fixture with its text changed, so failures start from a real template."""
    text = TEMPLATE.read_text()
    for old, new in edits:
        assert text.count(old) == 1
        text = text.replace(old, new)
    copy = directory / TEMPLATE.name
    copy.write_text(text)
    return copy


def serials_on(sheet: Element) -> list[str]:
    return [
        "".join(element.itertext())
        for element in sheet.iter()
        if local_name(element) == "text" and element.get(INKSCAPE_LABEL) == SERIAL_LABEL
    ]


def order(sheets: int, first: int | None = None, expires: date | None = None) -> PassOrder:
    return PassOrder(sheets, "Front desk", first=first, expires=expires)


def logged_run(serials: range, expires: date) -> PassRun:
    return PassRun(serials, expires, "Front desk", NOW - timedelta(days=30))


def expiries_on(element: Element) -> list[str]:
    return [
        "".join(field.itertext())
        for field in element.iter()
        if field.get(INKSCAPE_LABEL) == EXPIRES_LABEL
    ]


def write_counter(directory: Path, next_serial: int) -> Path:
    counter = directory / "passes.toml"
    counter.write_text(f"next_serial = {next_serial}\n")
    return counter


def write_pdf(path: Path) -> None:
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.write(path)


def measured_in_slots(pass_bounds: Bounds) -> dict[str, Bounds]:
    """What Inkscape would report for a sheet with every pass at these bounds in its slot."""
    return {
        slot_id(slot): pass_bounds._replace(x=pass_bounds.x + x, y=pass_bounds.y + y)
        for slot, (x, y) in enumerate(AVERY_16431.offsets(), start=1)
    }


@pytest.fixture
def rendered_sheets(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Render each sheet to a blank page, with every pass measured inside its ticket.

    Returns the SVG of each sheet rendered.
    """
    rendered = []

    def render(source: Path, dest: Path) -> None:
        rendered.append(source.read_text())
        write_pdf(dest)

    monkeypatch.setattr(passes, "render", render)
    monkeypatch.setattr(passes, "measure_objects", lambda *_: measured_in_slots(PASS_BOUNDS))
    return rendered


def test_sheet_has_a_pass_in_every_slot_across_then_down() -> None:
    sheet = impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS, EXPIRES)

    copies = [child for child in sheet if child.get("transform")]
    assert [copy.get("transform") for copy in copies] == [
        f"translate({x:g},{y:g})" for x, y in AVERY_16431.offsets()
    ]
    assert AVERY_16431.offsets()[3:5] == [(612, 0), (0, 528)]


def test_sheet_serials_go_in_slot_order() -> None:
    sheet = impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS, EXPIRES)

    assert serials_on(sheet) == SERIALS


def test_sheet_ids_are_unique() -> None:
    sheet = impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS, EXPIRES)

    ids = [element.get("id") for element in sheet.iter() if element.get("id")]
    assert len(ids) > AVERY_16431.per_sheet
    assert len(ids) == len(set(ids))


def test_each_stub_clones_its_own_passes_serial() -> None:
    sheet = impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS, EXPIRES)
    by_id = {element.get("id"): element for element in sheet.iter()}

    stubs = [element for element in sheet.iter() if local_name(element) == "use"]
    cloned = [by_id[stub.get(XLINK_HREF, "").removeprefix("#")] for stub in stubs]
    assert ["".join(text.itertext()) for text in cloned] == SERIALS


def test_passes_share_the_templates_definitions() -> None:
    sheet = impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS, EXPIRES)

    gradients = [element for element in sheet.iter() if local_name(element) == "linearGradient"]
    fills = {element.get("style") for element in sheet.iter() if local_name(element) == "rect"}
    assert len(gradients) == 1
    assert fills == {"fill:url(#band-colors)"}


def test_sheet_needs_a_serial_for_every_slot() -> None:
    with pytest.raises(ValueError, match="takes 8 serials"):
        impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS[:7], EXPIRES)


def test_template_page_is_accepted() -> None:
    assert check_page(parse_svg(TEMPLATE), AVERY_16431) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('width="8.5in"', 'width="8in"'),
        ('viewBox="0 0 816 1056"', 'viewBox="0 0 215.9 279.4"'),
    ],
    ids=["size", "units"],
)
def test_page_that_isnt_the_stock_is_refused(tmp_path: Path, old: str, new: str) -> None:
    root = parse_svg(edited_copy(tmp_path, (old, new)))

    [problem] = check_page(root, AVERY_16431)

    assert problem.kind is ProblemKind.LAYOUT
    assert "Avery 16431 needs the page to be 8.5 x 11 in" in problem.message


def test_template_serial_is_accepted() -> None:
    assert check_serial(pass_artwork(parse_svg(TEMPLATE))) == []


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('inkscape:label="serial"><tspan', "><tspan", "but has 0"),
        ('id="admit"', 'id="admit" inkscape:label="serial"', "but has 2"),
        (">012345<", ">012<tspan>345</tspan><", "one piece of text in one style"),
        (">012345<", "><tspan>012</tspan>345<", "one piece of text in one style"),
    ],
    ids=["no serial", "two serials", "split within", "split after"],
)
def test_template_with_unusable_serial_is_refused(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    root = parse_svg(edited_copy(tmp_path, (old, new)))

    [problem] = check_serial(pass_artwork(root))

    assert problem.kind is ProblemKind.SERIAL
    assert message in problem.message


def test_serial_in_the_definitions_is_not_on_the_pass(tmp_path: Path) -> None:
    serial_in_defs = '<defs id="defs1"><text inkscape:label="serial">1</text>'
    template = edited_copy(tmp_path, ('<defs\n     id="defs1">', serial_in_defs))

    assert check_serial(pass_artwork(parse_svg(template))) == []


@pytest.mark.parametrize(
    ("day", "expires"),
    [
        (date(2026, 12, 7), date(2027, 12, 31)),
        (date(2027, 1, 1), date(2028, 1, 31)),
        (date(2027, 2, 10), date(2028, 2, 29)),
        (date(2028, 2, 29), date(2029, 2, 28)),
        (date(2027, 4, 30), date(2028, 4, 30)),
    ],
    ids=["december", "first of month", "into a leap year", "out of a leap day", "30 days"],
)
def test_passes_expire_at_the_end_of_the_month_a_year_on(day: date, expires: date) -> None:
    assert expiry_for(day) == expires


def test_expiry_is_written_zero_padded() -> None:
    assert format_expiry(date(2028, 1, 5)) == "01/05/2028"


def test_template_expiry_is_accepted() -> None:
    assert check_expiry(pass_artwork(parse_svg(TEMPLATE))) == []


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (' inkscape:label="expires"', "", 'one text labeled "expires", but has 0'),
        ('id="admit"', 'id="admit" inkscape:label="expires"', "but has 2"),
        ("Good until 12/31/2027", "Good until the end of 2027", "one date written M/D/YYYY"),
        ("Good until 12/31/2027", "Good 1/1/2027 to 12/31/2027", "one date written M/D/YYYY"),
        ("12/31/2027", "12/31/<tspan>2027</tspan>", "one date written M/D/YYYY in one style"),
        (
            "12/31/2027",
            "12/31/<tspan>2027</tspan> (issued 1/1/2027)",
            "one date written M/D/YYYY in one style",
        ),
    ],
    ids=["no label", "two labels", "no date", "two dates", "split date", "split and whole"],
)
def test_template_with_unusable_expiry_is_refused(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    root = parse_svg(edited_copy(tmp_path, (old, new)))

    [problem] = check_expiry(pass_artwork(root))

    assert problem.kind is ProblemKind.EXPIRY
    assert message in problem.message


def test_expiry_replaces_only_the_date() -> None:
    artwork = pass_artwork(parse_svg(TEMPLATE))

    set_expiry(artwork, "01/31/2028")

    assert expiries_on(artwork) == ["Good until 01/31/2028"]


def test_template_references_are_accepted() -> None:
    assert check_references(parse_svg(TEMPLATE)) == []


@pytest.mark.parametrize(
    ("addition", "message"),
    [
        ("<style>#band { stroke: black }</style>", 'A <style> refers to "#band"'),
        ("<style>rect { fill: url(#band) }</style>", 'A <style> refers to "#band"'),
        ('<clipPath id="clip1"><use xlink:href="#band" /></clipPath>', 'use refers to "#band"'),
        (
            '<inkscape:path-effect id="effect1" linkeditempath="#band,0,1" />',
            'path-effect refers to "#band"',
        ),
    ],
    ids=["style selector", "style url", "clone", "path effect"],
)
def test_shared_reference_to_the_pass_is_refused(
    tmp_path: Path, addition: str, message: str
) -> None:
    template = edited_copy(tmp_path, ('<defs\n     id="defs1">', f'<defs id="defs1">{addition}'))

    [problem] = check_references(parse_svg(template))

    assert problem.kind is ProblemKind.REFERENCE
    assert message in problem.message


def test_style_on_the_pass_naming_its_own_id_is_refused(tmp_path: Path) -> None:
    template = edited_copy(tmp_path, ("<rect\n", "<style>#band { stroke: black }</style><rect\n"))

    [problem] = check_references(parse_svg(template))

    assert 'A <style> refers to "#band"' in problem.message


def test_measurements_are_read_among_inkscape_warnings() -> None:
    output = "svg1,0,0,816,1056\nWARNING: font, size, style\nsigns-slot-1,12,12,181.4,347.1\n"

    assert parse_measurements(output) == {
        "svg1": Bounds(0, 0, 816, 1056),
        "signs-slot-1": Bounds(12, 12, 181.4, 347.1),
    }


@pytest.mark.parametrize(
    "pass_bounds",
    [Bounds(0, 0, 204, 528), Bounds(-0.4, -0.4, 204.8, 528.8)],
    ids=["edge to edge", "within tolerance"],
)
def test_passes_inside_their_tickets_fit(
    monkeypatch: pytest.MonkeyPatch, pass_bounds: Bounds
) -> None:
    monkeypatch.setattr(passes, "measure_objects", lambda *_: measured_in_slots(pass_bounds))

    assert check_slots(TEMPLATE, AVERY_16431, SERIALS, {}) == []


@pytest.mark.parametrize(
    "pass_bounds",
    [Bounds(12, 12, 193, 300), Bounds(-1, 12, 100, 300), Bounds(12, -1, 100, 300)],
    ids=["right", "left", "top"],
)
def test_passes_outside_their_tickets_are_refused(
    monkeypatch: pytest.MonkeyPatch, pass_bounds: Bounds
) -> None:
    monkeypatch.setattr(passes, "measure_objects", lambda *_: measured_in_slots(pass_bounds))

    problems = check_slots(TEMPLATE, AVERY_16431, SERIALS, {})

    assert [problem.kind for problem in problems] == [ProblemKind.LAYOUT] * 8
    assert problems[7].message.startswith("Pass 000108 runs outside its 2.12 x 5.50 in ticket")


def test_pass_inkscape_doesnt_measure_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(passes, "measure_objects", lambda *_: {})

    with pytest.raises(RenderError, match="didn't measure the pass with serial 000101"):
        check_slots(TEMPLATE, AVERY_16431, SERIALS, {})


@pytest.mark.usefixtures("rendered_sheets")
def test_run_prints_full_sheets_and_logs_their_serials(tmp_path: Path) -> None:
    output = tmp_path / "passes.pdf"
    counter = write_counter(tmp_path, 101)
    sponsor = PassOrder(2, "Sponsor", message="Raffle prizes")

    run = print_passes(TEMPLATE, output, sponsor, counter, NOW)

    assert run == PassRun(range(101, 117), date(2028, 1, 31), "Sponsor", NOW, "Raffle prizes")
    assert len(PdfReader(output).pages) == 2
    assert read_ledger(counter) == Ledger(117, (run,))


def test_every_pass_shows_the_runs_expiry(tmp_path: Path, rendered_sheets: list[str]) -> None:
    print_passes(TEMPLATE, tmp_path / "passes.pdf", order(1), write_counter(tmp_path, 101), NOW)

    sheet = ElementTree.fromstring(rendered_sheets[0])
    assert expiries_on(sheet) == AVERY_16431.per_sheet * ["Good until 01/31/2028"]


def test_each_sheet_gets_the_next_serials(tmp_path: Path, rendered_sheets: list[str]) -> None:
    print_passes(TEMPLATE, tmp_path / "passes.pdf", order(2), write_counter(tmp_path, 101), NOW)

    second = ElementTree.fromstring(rendered_sheets[1])
    assert serials_on(second) == [f"{serial:06d}" for serial in range(109, 117)]


@pytest.mark.usefixtures("rendered_sheets")
def test_reprint_matches_the_passes_it_replaces(tmp_path: Path) -> None:
    counter = tmp_path / "passes.toml"
    original = logged_run(range(101, 117), date(2027, 6, 30))
    write_ledger(counter, Ledger(501, (original,)))

    run = print_passes(TEMPLATE, tmp_path / "passes.pdf", order(1, first=109), counter, NOW)

    assert (run.serials, run.expires, run.reprint) == (range(109, 117), date(2027, 6, 30), True)
    assert read_ledger(counter) == Ledger(501, (original, run))


@pytest.mark.parametrize(
    "runs",
    [(), (logged_run(range(101, 105), date(2027, 6, 30)),)],
    ids=["unlogged", "partly logged"],
)
def test_reprint_without_a_known_expiry_is_refused(
    tmp_path: Path, rendered_sheets: list[str], runs: tuple[PassRun, ...]
) -> None:
    counter = tmp_path / "passes.toml"
    write_ledger(counter, Ledger(501, runs))

    with pytest.raises(PassDataError, match="Give it with --expires"):
        print_passes(TEMPLATE, tmp_path / "passes.pdf", order(1, first=101), counter, NOW)

    assert rendered_sheets == []
    assert read_ledger(counter) == Ledger(501, runs)


@pytest.mark.usefixtures("rendered_sheets")
def test_expiry_given_is_used_even_for_unlogged_reprints(tmp_path: Path) -> None:
    counter = write_counter(tmp_path, 501)
    reprint = order(1, first=101, expires=date(2027, 3, 31))

    run = print_passes(TEMPLATE, tmp_path / "passes.pdf", reprint, counter, NOW)

    assert run.expires == date(2027, 3, 31)


@pytest.mark.parametrize(
    "runs",
    [(), (logged_run(range(101, 109), date(2027, 1, 14)),)],
    ids=["given", "logged"],
)
def test_passes_that_have_already_expired_are_refused(
    tmp_path: Path, rendered_sheets: list[str], runs: tuple[PassRun, ...]
) -> None:
    counter = tmp_path / "passes.toml"
    write_ledger(counter, Ledger(501, runs))
    expires = None if runs else date(2027, 1, 14)

    with pytest.raises(PassDataError, match="01/14/2027 have already expired"):
        print_passes(
            TEMPLATE, tmp_path / "passes.pdf", order(1, first=101, expires=expires), counter, NOW
        )

    assert rendered_sheets == []


@pytest.mark.usefixtures("rendered_sheets")
def test_passes_expiring_today_are_printed(tmp_path: Path) -> None:
    today = order(1, expires=NOW.date())

    run = print_passes(TEMPLATE, tmp_path / "passes.pdf", today, write_counter(tmp_path, 1), NOW)

    assert run.expires == NOW.date()


def test_passes_for_nobody_are_refused() -> None:
    with pytest.raises(PassDataError, match="Say who the passes are for"):
        PassOrder(1, " ")


@pytest.mark.parametrize("first", [501, 497], ids=["unprinted", "partly unprinted"])
def test_reprint_of_serials_not_yet_printed_is_refused(
    tmp_path: Path, rendered_sheets: list[str], first: int
) -> None:
    counter = write_counter(tmp_path, 501)

    with pytest.raises(PassDataError, match="haven't been printed yet"):
        print_passes(
            TEMPLATE,
            tmp_path / "passes.pdf",
            order(1, first=first, expires=date(2027, 6, 30)),
            counter,
            NOW,
        )

    assert rendered_sheets == []
    assert read_ledger(counter) == Ledger(501)


def test_failed_render_writes_nothing_and_uses_no_serials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def render(source: Path, dest: Path) -> None:
        raise TemplateCheckError([Problem(ProblemKind.FONT, "Font not available: Courier")])

    monkeypatch.setattr(passes, "render", render)
    output = tmp_path / "passes.pdf"
    counter = write_counter(tmp_path, 101)

    with pytest.raises(TemplateCheckError):
        print_passes(TEMPLATE, output, order(1), counter, NOW)

    assert not output.exists()
    assert read_ledger(counter).next_serial == 101


@pytest.mark.usefixtures("rendered_sheets")
def test_pass_outside_its_ticket_writes_nothing_and_uses_no_serials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    too_wide = PASS_BOUNDS._replace(width=300)
    monkeypatch.setattr(passes, "measure_objects", lambda *_: measured_in_slots(too_wide))
    output = tmp_path / "passes.pdf"
    counter = write_counter(tmp_path, 101)

    with pytest.raises(TemplateCheckError):
        print_passes(TEMPLATE, output, order(1), counter, NOW)

    assert not output.exists()
    assert read_ledger(counter).next_serial == 101


def test_counter_changed_during_the_run_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "passes.pdf"
    counter = write_counter(tmp_path, 101)

    def render_while_another_run_prints(source: Path, dest: Path) -> None:
        write_counter(tmp_path, 109)
        write_pdf(dest)

    monkeypatch.setattr(passes, "render", render_while_another_run_prints)
    monkeypatch.setattr(passes, "measure_objects", lambda *_: measured_in_slots(PASS_BOUNDS))

    with pytest.raises(PassDataError, match="changed during this run"):
        print_passes(TEMPLATE, output, order(1), counter, NOW)

    assert not output.exists()


@pytest.mark.usefixtures("rendered_sheets")
def test_failed_write_names_the_serials_it_used_and_how_to_reprint_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def publish(staged: Path, dest: Path) -> None:
        raise RenderError(f"Could not write {dest}: No space left on device")

    monkeypatch.setattr(passes, "publish", publish)
    counter = write_counter(tmp_path, 101)

    with pytest.raises(RenderError) as error:
        print_passes(TEMPLATE, tmp_path / "passes.pdf", order(1), counter, NOW)

    assert "No space left on device" in str(error.value)
    assert "Serials 000101 to 000108 were used but not written" in str(error.value)
    assert "--first 101" in str(error.value)
    assert read_ledger(counter).next_serial == 109


def test_template_problems_are_all_listed_before_using_any_serials(
    tmp_path: Path, rendered_sheets: list[str]
) -> None:
    template = edited_copy(
        tmp_path,
        ('width="8.5in"', 'width="8in"'),
        ('inkscape:label="serial"><tspan', "><tspan"),
        ("<rect\n", "<style>#band { stroke: black }</style><rect\n"),
        (' inkscape:label="expires"', ""),
    )
    counter = write_counter(tmp_path, 1)

    with pytest.raises(TemplateCheckError) as error:
        print_passes(template, tmp_path / "passes.pdf", order(1), counter, NOW)

    assert {problem.kind for problem in error.value.problems} == {
        ProblemKind.LAYOUT,
        ProblemKind.SERIAL,
        ProblemKind.REFERENCE,
        ProblemKind.EXPIRY,
    }
    assert rendered_sheets == []
    assert read_ledger(counter).next_serial == 1


def test_relative_image_links_point_at_the_same_file_from_the_sheet(
    tmp_path: Path, rendered_sheets: list[str]
) -> None:
    (tmp_path / "logo.png").write_bytes(b"")
    template = edited_copy(tmp_path, ("<rect\n", '<image xlink:href="logo.png" /><rect\n'))

    print_passes(template, tmp_path / "passes.pdf", order(1), write_counter(tmp_path, 1), NOW)

    sheet = ElementTree.fromstring(rendered_sheets[0])
    images = [element for element in sheet.iter() if local_name(element) == "image"]
    assert {image.get(XLINK_HREF) for image in images} == {(tmp_path / "logo.png").as_uri()}


@pytest.mark.parametrize("name", ["pass.sla", "absent.svg"])
def test_template_must_be_an_svg_file(tmp_path: Path, name: str) -> None:
    with pytest.raises(RenderError, match="need an Inkscape SVG template"):
        print_passes(
            tmp_path / name, tmp_path / "out.pdf", order(1), write_counter(tmp_path, 1), NOW
        )


def test_run_is_described_with_its_serials_and_expiry() -> None:
    run = PassRun(range(9, 17), date(2028, 1, 31), "Front desk", NOW)

    assert describe_passes(run, Path("passes.pdf")) == (
        "Wrote 8 passes, 000009 to 000016, good until 01/31/2028, to passes.pdf"
    )
