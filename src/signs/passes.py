"""Print sheets of passes, each with its own serial, from a template holding one pass.

The template's page is a sheet of ticket stock with one pass drawn in its first slot.
Every slot gets a copy of that pass with the next serial from the counter, and every
pass in a run gets the same expiry date.
"""

import calendar
import math
import re
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime
from itertools import batched
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal, NamedTuple

from signs.fonts import font_environment, has_text
from signs.output import check_one_page, check_output, join_pdfs, publish
from signs.problems import (
    PassDataError,
    Problem,
    ProblemKind,
    RenderError,
    TemplateCheckError,
)
from signs.render import render
from signs.serials import (
    Ledger,
    PassRun,
    allocate_serials,
    format_serial,
    read_ledger,
    reserve_serials,
)
from signs.svg import (
    INKSCAPE_LABEL,
    PX_PER_INCH,
    SVG_G,
    absolute_image_links,
    length_in_inches,
    local_name,
    parse_svg,
    suffix_ids,
    write_svg,
)
from signs.tools import run_tool

if TYPE_CHECKING:
    from xml.etree.ElementTree import Element

SERIAL_LABEL = "serial"
EXPIRES_LABEL = "expires"
# The expiry is written M/D/YYYY in the template, and replaced zero-padded
DATE_TEXT = re.compile(r"\b\d{1,2}/\d{1,2}/\d{4}\b")
TEXT_ELEMENTS = {"text", "tspan"}
# Kept once on the sheet and shared by every pass, rather than copied into each slot
SHEET_ELEMENTS = {"defs", "namedview", "metadata"}
PAGE_TOLERANCE_IN = 0.01
# Inkscape's bounding boxes wobble by a fraction of a pixel
BOUNDS_TOLERANCE_PX = 0.5
# An id after `#`, in a link, `url()`, path effect parameter or CSS
ID_REFERENCE = re.compile(r"#([A-Za-z_][\w.:-]*)")


@dataclass(frozen=True)
class SheetLayout:
    """A sheet of ticket stock cut into equal slots, one pass to a slot, in px at 96 per inch."""

    name: str
    page_width: float
    page_height: float
    slot_width: float
    slot_height: float
    columns: int
    rows: int

    @property
    def per_sheet(self) -> int:
        return self.columns * self.rows

    def offsets(self) -> list[tuple[float, float]]:
        """Return where each slot starts, across the top row and then each row below."""
        return [
            (column * self.slot_width, row * self.slot_height)
            for row in range(self.rows)
            for column in range(self.columns)
        ]


# Letter-size sheets of 2-1/8" x 5-1/2" tickets with tear-off stubs, edge to edge
AVERY_16431 = SheetLayout(
    "Avery 16431",
    page_width=816,
    page_height=1056,
    slot_width=204,
    slot_height=528,
    columns=4,
    rows=2,
)


@dataclass(frozen=True)
class PassOrder:
    """What a person asks to print.

    `first` reprints from a given serial, and `expires` overrides the usual expiry date.
    """

    sheets: int
    recipient: str
    message: str | None = None
    first: int | None = None
    expires: date | None = None

    def __post_init__(self) -> None:
        if self.sheets < 1:
            raise ValueError(f"Can't print {self.sheets} sheets")
        if not self.recipient.strip():
            raise PassDataError("Say who the passes are for")


class Bounds(NamedTuple):
    """Where Inkscape draws something, in px."""

    x: float
    y: float
    width: float
    height: float

    def fits_in(self, width: float, height: float) -> bool:
        """Say whether this lies within a box of this size at the origin."""
        return (
            self.x >= -BOUNDS_TOLERANCE_PX
            and self.y >= -BOUNDS_TOLERANCE_PX
            and self.x + self.width <= width + BOUNDS_TOLERANCE_PX
            and self.y + self.height <= height + BOUNDS_TOLERANCE_PX
        )


def inches(px: float) -> str:
    return f"{px / PX_PER_INCH:.2f}"


def parse_view_box(root: Element) -> list[float]:
    """Return the page's viewBox numbers, or nothing if it has no readable viewBox."""
    try:
        return [float(number) for number in root.get("viewBox", "").replace(",", " ").split()]
    except ValueError:
        return []


def check_page(root: Element, layout: SheetLayout) -> list[Problem]:
    """Refuse a page that isn't the stock, or whose units aren't px, which slots are in."""
    width = layout.page_width / PX_PER_INCH
    height = layout.page_height / PX_PER_INCH
    expected_box = [0, 0, layout.page_width, layout.page_height]
    found_box = parse_view_box(root)
    found = [length_in_inches(root.get("width")), length_in_inches(root.get("height"))]
    size_matches = all(
        value is not None and math.isclose(value, wanted, abs_tol=PAGE_TOLERANCE_IN)
        for value, wanted in zip(found, [width, height], strict=True)
    )
    box_matches = len(found_box) == len(expected_box) and all(
        math.isclose(value, wanted) for value, wanted in zip(found_box, expected_box, strict=True)
    )
    if size_matches and box_matches:
        return []
    wanted_box = " ".join(f"{number:g}" for number in expected_box)
    return [
        Problem(
            ProblemKind.LAYOUT,
            f"{layout.name} needs the page to be {width:g} x {height:g} in, with viewBox "
            f'"{wanted_box}", but the template has width {root.get("width")}, '
            f'height {root.get("height")} and viewBox "{root.get("viewBox")}"',
        )
    ]


def pass_artwork(root: Element) -> Element:
    """Return a copy of the template's pass: everything it draws, in one group."""
    group = root.makeelement(SVG_G, {})
    group.extend(deepcopy(child) for child in root if local_name(child) not in SHEET_ELEMENTS)
    return group


def serial_texts(artwork: Element) -> list[Element]:
    return [
        element
        for element in artwork.iter()
        if local_name(element) == "text" and element.get(INKSCAPE_LABEL) == SERIAL_LABEL
    ]


type TextRun = tuple[Element, Literal["text", "tail"]]


def text_runs(text: Element) -> list[TextRun]:
    """Return where each piece of a text element's characters is stored.

    A piece is an element's own text or, for the elements inside, the text after it.
    Text styled differently in places is split into pieces.
    """
    runs: list[TextRun] = []
    for element in text.iter():
        if has_text(element.text):
            runs.append((element, "text"))
        if element is not text and has_text(element.tail):
            runs.append((element, "tail"))
    return runs


def check_serial(artwork: Element) -> list[Problem]:
    texts = serial_texts(artwork)
    if len(texts) != 1:
        return [
            Problem(
                ProblemKind.SERIAL,
                f'The pass needs one text labeled "{SERIAL_LABEL}", but has {len(texts)}',
            )
        ]
    run_count = len(text_runs(texts[0]))
    if run_count != 1:
        return [
            Problem(
                ProblemKind.SERIAL,
                f"The serial must be one piece of text in one style, but has {run_count}",
            )
        ]
    return []


def set_serial(artwork: Element, serial: str) -> None:
    """Replace the serial's text, refusing artwork without exactly one place for it."""
    problems = check_serial(artwork)
    if problems:
        raise TemplateCheckError(problems)
    element, place = text_runs(serial_texts(artwork)[0])[0]
    setattr(element, place, serial)


def check_references(root: Element) -> list[Problem]:
    """Refuse references to the pass that copying it would break, without any error.

    Every copy's ids get a suffix, so the original ids are gone from the sheet. References
    from the shared definitions, and CSS, which isn't rewritten, would point at nothing.
    """
    pass_ids = {element.get("id") for element in pass_artwork(root).iter()} - {None}
    problems = []
    for element in root.iter():
        if local_name(element) == "style":
            names = set(ID_REFERENCE.findall("".join(element.itertext())))
            problems += [
                Problem(
                    ProblemKind.REFERENCE,
                    f'A <style> refers to "#{name}" on the pass, which every copy renames. '
                    "Style the object itself instead",
                )
                for name in sorted(names & pass_ids)
            ]
    shared = [child for child in root if local_name(child) in SHEET_ELEMENTS]
    for element in (descendant for child in shared for descendant in child.iter()):
        names = {name for value in element.attrib.values() for name in ID_REFERENCE.findall(value)}
        problems += [
            Problem(
                ProblemKind.REFERENCE,
                f'The shared {local_name(element)} refers to "#{name}" on the pass, which '
                "every copy renames. Flatten what uses it, such as with Path > Object to Path",
            )
            for name in sorted(names & pass_ids)
        ]
    return problems


def expiry_for(day: date) -> date:
    """Return the end of the same month a year after `day`, when passes printed then expire."""
    year = day.year + 1
    return date(year, day.month, calendar.monthrange(year, day.month)[1])


def format_expiry(expires: date) -> str:
    """Write a date zero-padded, so it always takes the room the design left for it."""
    return f"{expires:%m/%d/%Y}"


def expiry_fields(artwork: Element) -> list[Element]:
    """Return the texts or text spans labeled to hold the expiry date."""
    return [
        element
        for element in artwork.iter()
        if local_name(element) in TEXT_ELEMENTS and element.get(INKSCAPE_LABEL) == EXPIRES_LABEL
    ]


def check_expiry(artwork: Element) -> list[Problem]:
    fields = expiry_fields(artwork)
    if len(fields) != 1:
        return [
            Problem(
                ProblemKind.EXPIRY,
                f'The pass needs one text labeled "{EXPIRES_LABEL}", but has {len(fields)}',
            )
        ]
    needs = f'The text labeled "{EXPIRES_LABEL}" needs one date written M/D/YYYY in one style'
    dates = len(DATE_TEXT.findall("".join(fields[0].itertext())))
    if dates != 1:
        return [Problem(ProblemKind.EXPIRY, f"{needs}, but has {dates}")]
    # A date split across styles isn't in any one piece, so it can't be replaced
    whole = sum(
        len(DATE_TEXT.findall(getattr(element, place))) for element, place in text_runs(fields[0])
    )
    if whole != 1:
        return [Problem(ProblemKind.EXPIRY, f"{needs}, but its date is split across styles")]
    return []


def set_expiry(artwork: Element, expires: str) -> None:
    """Replace the date in the expiry's text, leaving the words around it."""
    problems = check_expiry(artwork)
    if problems:
        raise TemplateCheckError(problems)
    for element, place in text_runs(expiry_fields(artwork)[0]):
        setattr(element, place, DATE_TEXT.sub(expires, getattr(element, place)))


def slot_id(slot: int) -> str:
    return f"signs-slot-{slot}"


def impose_sheet(
    root: Element, layout: SheetLayout, serials: Sequence[str], expires: str
) -> Element:
    """Return a sheet with a copy of the template's pass in each slot, with a serial each."""
    if len(serials) != layout.per_sheet:
        raise ValueError(f"A sheet takes {layout.per_sheet} serials, not {len(serials)}")
    sheet = root.makeelement(root.tag, dict(root.attrib))
    sheet.extend(deepcopy(child) for child in root if local_name(child) in SHEET_ELEMENTS)
    for slot, ((x, y), serial) in enumerate(zip(layout.offsets(), serials, strict=True), start=1):
        artwork = pass_artwork(root)
        suffix_ids(artwork, f"-pass{slot}")
        artwork.set("id", slot_id(slot))
        artwork.set("transform", f"translate({x:g},{y:g})")
        set_serial(artwork, serial)
        set_expiry(artwork, expires)
        sheet.append(artwork)
    return sheet


def parse_measurements(output: str) -> dict[str, Bounds]:
    """Read Inkscape's `id,x,y,width,height` lines, skipping any warnings among them."""
    measured = {}
    for line in output.splitlines():
        object_id, *numbers = line.split(",")
        if len(numbers) != len(Bounds._fields):
            continue
        try:
            x, y, width, height = (float(number) for number in numbers)
        except ValueError:
            continue
        measured[object_id] = Bounds(x, y, width, height)
    return measured


def measure_objects(svg: Path, env: Mapping[str, str]) -> dict[str, Bounds]:
    """Return where Inkscape draws each object in an SVG, by id."""
    result = run_tool(["inkscape", "--query-all", str(svg)], env)
    if result.returncode != 0:
        raise RenderError(f"Inkscape could not measure {svg}:\n{result.output}")
    return parse_measurements(result.output)


def check_slots(
    svg: Path, layout: SheetLayout, serials: Sequence[str], env: Mapping[str, str]
) -> list[Problem]:
    """Refuse passes that stray out of their tickets, as laid out with their real serials."""
    measured = measure_objects(svg, env)
    problems = []
    for slot, ((x, y), serial) in enumerate(zip(layout.offsets(), serials, strict=True), start=1):
        bounds = measured.get(slot_id(slot))
        if bounds is None:
            raise RenderError(f"Inkscape didn't measure the pass with serial {serial}")
        within = bounds._replace(x=bounds.x - x, y=bounds.y - y)
        if not within.fits_in(layout.slot_width, layout.slot_height):
            problems.append(
                Problem(
                    ProblemKind.LAYOUT,
                    f"Pass {serial} runs outside its {inches(layout.slot_width)} x "
                    f"{inches(layout.slot_height)} in ticket, onto the next: it spans "
                    f"{inches(within.x)} to {inches(within.x + within.width)} in across "
                    f"and {inches(within.y)} to {inches(within.y + within.height)} in down",
                )
            )
    return problems


def render_sheet(
    root: Element,
    layout: SheetLayout,
    serials: Sequence[str],
    expires: str,
    svg: Path,
    env: Mapping[str, str],
) -> Path:
    """Render and check one sheet of passes, returning its PDF."""
    write_svg(impose_sheet(root, layout, serials, expires), svg)
    pdf = svg.with_suffix(".pdf")
    render(svg, pdf)
    check_one_page(pdf)
    problems = check_slots(svg, layout, serials, env)
    if problems:
        raise TemplateCheckError(problems)
    return pdf


def render_sheets(
    root: Element, layout: SheetLayout, serials: range, expires: str, work: Path
) -> Path:
    """Render every sheet into one PDF in `work`, returning it."""
    with font_environment() as env:
        pdfs = [
            render_sheet(
                root,
                layout,
                [format_serial(serial) for serial in batch],
                expires,
                work / f"sheet-{number}.svg",
                env,
            )
            for number, batch in enumerate(batched(serials, layout.per_sheet, strict=True), start=1)
        ]
    joined = work / "passes.pdf"
    join_pdfs(pdfs, joined)
    return joined


def load_pass_template(template: Path, layout: SheetLayout) -> Element:
    """Read and check a template, ready to copy from wherever the sheets are written."""
    if template.suffix.lower() != ".svg" or not template.is_file():
        raise RenderError(f"Passes need an Inkscape SVG template, but found: {template}")
    root = parse_svg(template)
    artwork = pass_artwork(root)
    problems = (
        check_page(root, layout)
        + check_serial(artwork)
        + check_expiry(artwork)
        + check_references(root)
    )
    if problems:
        raise TemplateCheckError(problems)
    absolute_image_links(root, template)
    return root


def choose_expiry(order: PassOrder, ledger: Ledger, serials: range, today: date) -> date:
    """Return the date passes expire, which a reprint takes from the passes it replaces."""
    if order.expires is not None:
        expires = order.expires
    elif order.first is None:
        expires = expiry_for(today)
    else:
        logged = ledger.expiry_of(serials)
        if logged is None:
            raise PassDataError(
                f"Serials {format_serial(serials[0])} to {format_serial(serials[-1])} aren't "
                "all logged with one expiry date. Give it with --expires YYYY-MM-DD"
            )
        expires = logged
    if expires < today:
        raise PassDataError(f"Passes good until {format_expiry(expires)} have already expired")
    return expires


def print_passes(
    template: Path,
    dest: Path,
    order: PassOrder,
    counter: Path,
    now: datetime,
    layout: SheetLayout = AVERY_16431,
) -> PassRun:
    """Print full sheets of passes into one PDF, logging the run and reserving its serials.

    Every sheet is rendered and checked before the counter moves, and the counter moves
    before the PDF is written. A failed run uses no serials, and an interrupted one can
    leave a gap in them, but never a duplicate.
    """
    check_output(template, dest)
    ledger_at_start = read_ledger(counter)
    start = ledger_at_start.next_serial if order.first is None else order.first
    serials = allocate_serials(start, order.sheets * layout.per_sheet)
    if order.first is not None and serials.stop > ledger_at_start.next_serial:
        # Printing them would skip serials, and log new passes as reprints
        raise PassDataError(
            f"Serials {format_serial(serials[0])} to {format_serial(serials[-1])} haven't "
            f"been printed yet, so can't be reprinted. The next serial is "
            f"{format_serial(ledger_at_start.next_serial)}"
        )
    expires = choose_expiry(order, ledger_at_start, serials, now.date())
    root = load_pass_template(template, layout)
    run = PassRun(
        serials, expires, order.recipient, now, order.message, reprint=order.first is not None
    )
    with TemporaryDirectory(prefix="signs-passes-") as work:
        joined = render_sheets(root, layout, serials, format_expiry(expires), Path(work))
        reserve_serials(counter, run, ledger_at_start)
        try:
            publish(joined, dest)
        except RenderError as error:
            used = f"{format_serial(serials[0])} to {format_serial(serials[-1])}"
            raise RenderError(
                f"{error}\nSerials {used} were used but not written. "
                f"Print them with --first {serials[0]}"
            ) from error
    return run


def describe_passes(run: PassRun, dest: Path) -> str:
    """Return what to tell a person about a run."""
    first, last = format_serial(run.serials[0]), format_serial(run.serials[-1])
    return (
        f"Wrote {len(run.serials)} passes, {first} to {last}, good until "
        f"{format_expiry(run.expires)}, to {dest}"
    )
