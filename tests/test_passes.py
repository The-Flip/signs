"""Laying out passes and running a print, with the slow Inkscape steps replaced."""

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from defusedxml import ElementTree
from pypdf import PdfReader, PdfWriter

from signs import passes
from signs.passes import (
    AVERY_16431,
    SERIAL_LABEL,
    Bounds,
    PassRun,
    check_page,
    check_references,
    check_serial,
    check_slots,
    describe_passes,
    impose_sheet,
    parse_measurements,
    pass_artwork,
    print_passes,
    slot_id,
)
from signs.problems import PassDataError, Problem, ProblemKind, RenderError, TemplateCheckError
from signs.serials import read_next_serial
from signs.svg import INKSCAPE_LABEL, XLINK_HREF, local_name, parse_svg

if TYPE_CHECKING:
    from xml.etree.ElementTree import Element

TEMPLATE = Path(__file__).parent / "fixtures" / "pass.svg"
SERIALS = [f"00010{slot}" for slot in range(1, 9)]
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
    sheet = impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS)

    copies = [child for child in sheet if child.get("transform")]
    assert [copy.get("transform") for copy in copies] == [
        f"translate({x:g},{y:g})" for x, y in AVERY_16431.offsets()
    ]
    assert AVERY_16431.offsets()[3:5] == [(612, 0), (0, 528)]


def test_sheet_serials_go_in_slot_order() -> None:
    sheet = impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS)

    assert serials_on(sheet) == SERIALS


def test_sheet_ids_are_unique() -> None:
    sheet = impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS)

    ids = [element.get("id") for element in sheet.iter() if element.get("id")]
    assert len(ids) > AVERY_16431.per_sheet
    assert len(ids) == len(set(ids))


def test_each_stub_clones_its_own_passes_serial() -> None:
    sheet = impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS)
    by_id = {element.get("id"): element for element in sheet.iter()}

    stubs = [element for element in sheet.iter() if local_name(element) == "use"]
    cloned = [by_id[stub.get(XLINK_HREF, "").removeprefix("#")] for stub in stubs]
    assert ["".join(text.itertext()) for text in cloned] == SERIALS


def test_passes_share_the_templates_definitions() -> None:
    sheet = impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS)

    gradients = [element for element in sheet.iter() if local_name(element) == "linearGradient"]
    fills = {element.get("style") for element in sheet.iter() if local_name(element) == "rect"}
    assert len(gradients) == 1
    assert fills == {"fill:url(#band-colors)"}


def test_sheet_needs_a_serial_for_every_slot() -> None:
    with pytest.raises(ValueError, match="takes 8 serials"):
        impose_sheet(parse_svg(TEMPLATE), AVERY_16431, SERIALS[:7])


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
def test_run_prints_full_sheets_and_reserves_their_serials(tmp_path: Path) -> None:
    output = tmp_path / "passes.pdf"
    counter = write_counter(tmp_path, 101)

    run = print_passes(TEMPLATE, output, 2, counter)

    assert run == PassRun(2, range(101, 117))
    assert len(PdfReader(output).pages) == 2
    assert read_next_serial(counter) == 117


def test_each_sheet_gets_the_next_serials(tmp_path: Path, rendered_sheets: list[str]) -> None:
    print_passes(TEMPLATE, tmp_path / "passes.pdf", 2, write_counter(tmp_path, 101))

    second = ElementTree.fromstring(rendered_sheets[1])
    assert serials_on(second) == [f"{serial:06d}" for serial in range(109, 117)]


@pytest.mark.usefixtures("rendered_sheets")
def test_reprint_uses_the_serials_asked_for(tmp_path: Path) -> None:
    counter = write_counter(tmp_path, 501)

    run = print_passes(TEMPLATE, tmp_path / "passes.pdf", 1, counter, first=101)

    assert run.serials == range(101, 109)
    assert read_next_serial(counter) == 501


def test_failed_render_writes_nothing_and_uses_no_serials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def render(source: Path, dest: Path) -> None:
        raise TemplateCheckError([Problem(ProblemKind.FONT, "Font not available: Courier")])

    monkeypatch.setattr(passes, "render", render)
    output = tmp_path / "passes.pdf"
    counter = write_counter(tmp_path, 101)

    with pytest.raises(TemplateCheckError):
        print_passes(TEMPLATE, output, 1, counter)

    assert not output.exists()
    assert read_next_serial(counter) == 101


@pytest.mark.usefixtures("rendered_sheets")
def test_pass_outside_its_ticket_writes_nothing_and_uses_no_serials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    too_wide = PASS_BOUNDS._replace(width=300)
    monkeypatch.setattr(passes, "measure_objects", lambda *_: measured_in_slots(too_wide))
    output = tmp_path / "passes.pdf"
    counter = write_counter(tmp_path, 101)

    with pytest.raises(TemplateCheckError):
        print_passes(TEMPLATE, output, 1, counter)

    assert not output.exists()
    assert read_next_serial(counter) == 101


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

    with pytest.raises(PassDataError, match="changed from 101 to 109"):
        print_passes(TEMPLATE, output, 1, counter)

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
        print_passes(TEMPLATE, tmp_path / "passes.pdf", 1, counter)

    assert "No space left on device" in str(error.value)
    assert "Serials 000101 to 000108 were used but not written" in str(error.value)
    assert "--first 101" in str(error.value)
    assert read_next_serial(counter) == 109


def test_template_problems_are_all_listed_before_using_any_serials(
    tmp_path: Path, rendered_sheets: list[str]
) -> None:
    template = edited_copy(
        tmp_path,
        ('width="8.5in"', 'width="8in"'),
        ('inkscape:label="serial"><tspan', "><tspan"),
        ("<rect\n", "<style>#band { stroke: black }</style><rect\n"),
    )
    counter = write_counter(tmp_path, 1)

    with pytest.raises(TemplateCheckError) as error:
        print_passes(template, tmp_path / "passes.pdf", 1, counter)

    assert {problem.kind for problem in error.value.problems} == {
        ProblemKind.LAYOUT,
        ProblemKind.SERIAL,
        ProblemKind.REFERENCE,
    }
    assert rendered_sheets == []
    assert read_next_serial(counter) == 1


def test_relative_image_links_point_at_the_same_file_from_the_sheet(
    tmp_path: Path, rendered_sheets: list[str]
) -> None:
    (tmp_path / "logo.png").write_bytes(b"")
    template = edited_copy(tmp_path, ("<rect\n", '<image xlink:href="logo.png" /><rect\n'))

    print_passes(template, tmp_path / "passes.pdf", 1, write_counter(tmp_path, 1))

    sheet = ElementTree.fromstring(rendered_sheets[0])
    images = [element for element in sheet.iter() if local_name(element) == "image"]
    assert {image.get(XLINK_HREF) for image in images} == {(tmp_path / "logo.png").as_uri()}


@pytest.mark.parametrize("name", ["pass.sla", "absent.svg"])
def test_template_must_be_an_svg_file(tmp_path: Path, name: str) -> None:
    with pytest.raises(RenderError, match="need an Inkscape SVG template"):
        print_passes(tmp_path / name, tmp_path / "out.pdf", 1, write_counter(tmp_path, 1))


@pytest.mark.parametrize(
    ("run", "message"),
    [
        (PassRun(1, range(9, 17)), "Wrote 1 sheet of passes 000009 to 000016 to passes.pdf"),
        (PassRun(2, range(1, 17)), "Wrote 2 sheets of passes 000001 to 000016 to passes.pdf"),
    ],
)
def test_run_is_described_with_its_serials(run: PassRun, message: str) -> None:
    assert describe_passes(run, Path("passes.pdf")) == message
