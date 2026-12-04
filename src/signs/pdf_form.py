"""Fill in PDF forms, refusing anything that would print wrong.

A filled form is flattened, so what the recipient sees can't be edited or reflowed by
their viewer. Like the sign exporters, pypdf reports success on a wrong form: it truncates
text that's too long and ignores fields it can't find. So every value is checked first.
"""

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from pypdf import PageObject, PdfReader, PdfWriter, Transformation
from pypdf.errors import PdfReadError
from pypdf.generic import (
    ArrayObject,
    ContentStream,
    DictionaryObject,
    FloatObject,
    NameObject,
    PdfObject,
)

from signs.helvetica import WIDTHS
from signs.output import check_output, publish
from signs.problems import Problem, ProblemKind, RenderError, TemplateCheckError

# Field flags, from the PDF specification
MULTILINE = 1 << 12
COMB = 1 << 24

# pypdf insets text by this much from the widget's sides
TEXT_PADDING = 4

FONT_SETTING = re.compile(r"/(?P<font>\S+)\s+(?P<size>[\d.]+)\s+Tf")


def resolved(value: object) -> object:
    return value.get_object() if isinstance(value, PdfObject) else value


def dictionary(value: object) -> DictionaryObject:
    """Resolve a dictionary, treating anything else, including nothing, as an empty one."""
    value = resolved(value)
    return value if isinstance(value, DictionaryObject) else DictionaryObject()


@dataclass(frozen=True)
class Box:
    """An area of a page, in points from its bottom left corner."""

    left: float
    bottom: float
    right: float
    top: float

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.top - self.bottom


@dataclass(frozen=True)
class Stamp:
    """An image, such as a signature, scaled to fit a box on the form.

    It sits in the box's bottom left corner, as a signature sits on the start of its line.
    Its white is see-through, so a scan on white paper doesn't hide the form's lines.
    """

    label: str
    source: Path
    box: Box
    page: int = 0


@dataclass(frozen=True)
class FormTemplate:
    """A blank form, and every field that the code filling it expects it to have.

    Listing every field means a revised form is refused rather than misfilled.
    """

    path: Path
    fields: frozenset[str]


@dataclass(frozen=True)
class FormValues:
    """What to put on a form. `choices` maps a checkbox or radio field to the state to set."""

    text: Mapping[str, str] = field(default_factory=dict)
    choices: Mapping[str, str] = field(default_factory=dict)
    stamps: Sequence[Stamp] = ()


@dataclass(frozen=True)
class Widget:
    """Where a field appears on a page. A field can appear in more than one place."""

    name: str
    annotation: DictionaryObject

    def attribute(self, key: str) -> object:
        """Look a key up on the widget, then on the fields it belongs to, as PDF inherits them."""
        node = self.annotation
        while node:
            if key in node:
                return resolved(node[key])
            node = dictionary(node.get("/Parent"))
        return None

    @property
    def rect(self) -> Box:
        rect = resolved(self.annotation.get("/Rect"))
        if not isinstance(rect, ArrayObject) or len(rect) != 4:
            raise RenderError(f"Field {self.name!r} has no position on the page")
        x1, y1, x2, y2 = (float(value) for value in rect)
        return Box(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))

    @property
    def flags(self) -> int:
        value = self.attribute("/Ff")
        return int(value) if isinstance(value, int) else 0

    @property
    def states(self) -> set[str]:
        """The states a checkbox or radio button can show, such as `/1` or `/Off`."""
        return set(dictionary(dictionary(self.annotation.get("/AP")).get("/N")))


def qualified_name(annotation: DictionaryObject) -> str:
    """Name a widget's field as pypdf does, joining the names of the fields it's nested in."""
    names = []
    node = annotation
    while node:
        if "/T" in node:
            names.append(str(resolved(node["/T"])))
        node = dictionary(node.get("/Parent"))
    return ".".join(reversed(names))


def widgets(page: DictionaryObject) -> Iterator[Widget]:
    annotations = resolved(page.get("/Annots"))
    for reference in annotations if isinstance(annotations, ArrayObject) else ():
        annotation = dictionary(reference)
        if annotation.get("/Subtype") == "/Widget":
            yield Widget(qualified_name(annotation), annotation)


def font_widths(reader: PdfReader) -> Mapping[str, Mapping[str, int]]:
    """Map each form font we can measure, by its resource name, to its character widths."""
    resources = dictionary(dictionary(reader.root_object.get("/AcroForm")).get("/DR"))
    measurable = {}
    for name, font in dictionary(resources.get("/Font")).items():
        if dictionary(font).get("/BaseFont") == "/Helvetica":
            measurable[name.lstrip("/")] = WIDTHS
    return measurable


def check_fields(reader: PdfReader, template: FormTemplate, values: FormValues) -> list[Problem]:
    """Report a form whose fields aren't the ones expected, or values for fields it lacks."""
    actual = set(reader.get_fields() or {})
    problems = [
        Problem(ProblemKind.FIELD, f"Form is missing the {name!r} field; it may have been revised")
        for name in sorted(template.fields - actual)
    ]
    problems += [
        Problem(
            ProblemKind.FIELD, f"Form has an unexpected {name!r} field; it may have been revised"
        )
        for name in sorted(actual - template.fields)
    ]
    if problems:
        return problems

    by_name: dict[str, list[Widget]] = {}
    for page in reader.pages:
        for widget in widgets(page):
            by_name.setdefault(widget.name, []).append(widget)

    for name in values.text:
        found = by_name.get(name, [])
        if not found or any(widget.attribute("/FT") != "/Tx" for widget in found):
            problems.append(Problem(ProblemKind.FIELD, f"{name!r} is not a text field"))
    for name, state in values.choices.items():
        found = by_name.get(name, [])
        if not found or any(widget.attribute("/FT") != "/Btn" for widget in found):
            problems.append(
                Problem(ProblemKind.FIELD, f"{name!r} is not a checkbox or radio field")
            )
        elif not any(state in widget.states for widget in found):
            problems.append(Problem(ProblemKind.FIELD, f"{name!r} has no {state} choice"))
    return problems


def check_fits(reader: PdfReader, values: FormValues) -> list[Problem]:
    """Report any text that the form would cut off or couldn't show."""
    fonts = font_widths(reader)
    problems = []
    for page in reader.pages:
        for widget in widgets(page):
            value = values.text.get(widget.name)
            if value is not None:
                problems += check_fit(widget, value, fonts)
    return problems


def check_fit(widget: Widget, value: str, fonts: Mapping[str, Mapping[str, int]]) -> list[Problem]:
    name = widget.name
    if not value.strip():
        return [Problem(ProblemKind.FIELD, f"{name!r} is blank")]
    max_length = widget.attribute("/MaxLen")
    if isinstance(max_length, int) and len(value) > max_length:
        return [Problem(ProblemKind.OVERFLOW, f"{name!r} holds {max_length} characters: {value}")]
    if widget.flags & MULTILINE:
        return [Problem(ProblemKind.FIELD, f"Can't check the fit of multiline field {name!r}")]

    setting = FONT_SETTING.search(str(widget.attribute("/DA") or ""))
    widths = fonts.get(setting["font"]) if setting else None
    if setting is None or widths is None or float(setting["size"]) == 0:
        return [Problem(ProblemKind.FIELD, f"Can't measure the font of field {name!r}")]
    unprintable = sorted({char for char in value if char not in widths})
    if unprintable:
        return [
            Problem(ProblemKind.FIELD, f"{name!r} can't show {''.join(unprintable)!r}: {value}")
        ]
    if widget.flags & COMB:
        return []

    text_width = sum(widths[char] for char in value) * float(setting["size"]) / 1000
    if text_width > widget.rect.width - TEXT_PADDING:
        return [Problem(ProblemKind.OVERFLOW, f"Too long for the {name!r} field: {value}")]
    return []


def check_stamps(stamps: Sequence[Stamp]) -> list[Problem]:
    problems = []
    for stamp in stamps:
        try:
            with Image.open(stamp.source) as image:
                # Decode it all, since verify() passes a truncated JPEG
                image.load()
        except FileNotFoundError:
            problems.append(Problem(ProblemKind.IMAGE, f"{stamp.label} not found: {stamp.source}"))
        except (OSError, SyntaxError) as error:
            # Pillow raises SyntaxError for some damaged images
            problems.append(Problem(ProblemKind.IMAGE, f"{stamp.label} can't be read: {error}"))
    return problems


def normalize_rects(page: DictionaryObject) -> None:
    """Order each widget's corners, since pypdf misplaces text in a widget drawn upside down."""
    for widget in widgets(page):
        box = widget.rect
        corners = (box.left, box.bottom, box.right, box.top)
        widget.annotation[NameObject("/Rect")] = ArrayObject(FloatObject(c) for c in corners)


def on_white(image: Image.Image) -> Image.Image:
    """Flatten any transparency onto white paper."""
    paper = Image.new("RGB", image.size, "white")
    image = image.convert("RGBA")
    paper.paste(image, mask=image.getchannel("A"))
    return paper


def stamp_page(source: Path) -> PageObject:
    """Make an image into a page, one point per pixel, that darkens what's under it.

    Drawn in the Multiply blend mode, white leaves the form as it is, as clear paper would.
    """
    with Image.open(source) as image:
        pdf = BytesIO()
        on_white(image).save(pdf, format="PDF", resolution=72)
    page = PdfWriter(clone_from=pdf).pages[0]
    resources = dictionary(page.get("/Resources"))
    multiply = DictionaryObject({NameObject("/BM"): NameObject("/Multiply")})
    resources[NameObject("/ExtGState")] = DictionaryObject({NameObject("/Multiply"): multiply})
    page[NameObject("/Resources")] = resources
    original = page.get_contents()
    ink = ContentStream(None, None)
    ink.set_data(b"/Multiply gs\n" + (original.get_data() if original is not None else b""))
    page.replace_contents(ink)
    return page


def place(stamp: Stamp, writer: PdfWriter) -> None:
    """Scale a stamp to fit its box, keeping its shape."""
    image = stamp_page(stamp.source)
    media = image.mediabox
    scale = min(stamp.box.width / float(media.width), stamp.box.height / float(media.height))
    transform = (
        Transformation()
        .translate(-float(media.left), -float(media.bottom))
        .scale(scale)
        .translate(stamp.box.left, stamp.box.bottom)
    )
    writer.pages[stamp.page].merge_transformed_page(image, transform)


def filled(reader: PdfReader, values: FormValues) -> PdfWriter:
    """Return the form with its values drawn onto the page and no fields left."""
    writer = PdfWriter(clone_from=reader)
    for page in writer.pages:
        normalize_rects(page)
    writer.update_page_form_field_values(
        None, {**values.text, **values.choices}, auto_regenerate=False, flatten=True
    )
    # Flattening draws the values but keeps the fields, which would then show twice
    writer.remove_annotations(subtypes="/Widget")
    for page in writer.pages:
        annotations = resolved(page.get("/Annots"))
        if isinstance(annotations, ArrayObject) and not annotations:
            del page["/Annots"]
    del writer.root_object["/AcroForm"]
    for stamp in values.stamps:
        place(stamp, writer)
    return writer


def check_written(staged: Path, values: FormValues) -> None:
    """Confirm the written form shows every text value, so a fill can't vanish unnoticed."""
    shown = "".join("".join(page.extract_text().split()) for page in PdfReader(staged).pages)
    missing = [value for value in values.text.values() if "".join(value.split()) not in shown]
    if missing:
        raise RenderError(f"Filled form is missing: {', '.join(missing)}")


def fill_form(template: FormTemplate, values: FormValues, dest: Path) -> None:
    """Fill in a form and write it flattened to `dest`, or raise without writing anything."""
    check_output(template.path, dest)
    try:
        reader = PdfReader(template.path)
    except (OSError, PdfReadError) as error:
        raise RenderError(f"Could not read form {template.path}: {error}") from error

    problems = check_fields(reader, template, values)
    if not problems:
        problems = check_fits(reader, values)
    problems += check_stamps(values.stamps)
    if problems:
        raise TemplateCheckError(problems)

    with TemporaryDirectory(prefix="signs-form-") as work:
        staged = Path(work) / "form.pdf"
        filled(reader, values).write(staged)
        check_written(staged, values)
        publish(staged, dest)
