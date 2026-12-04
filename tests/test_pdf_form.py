import re
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, TextStringObject

from signs.crt61 import FORM
from signs.pdf_form import Box, FormTemplate, FormValues, Stamp, fill_form, on_white, widgets
from signs.problems import ProblemKind, RenderError, TemplateCheckError

# The bundled CRT-61 serves as a real form to fill. Its "17" radio has a Step 4
# choice, /1, and a Step 5 choice, /2.
DRAWING = re.compile(rb"([-\d.]+) [-\d.]+ [-\d.]+ ([-\d.]+) ([-\d.]+) ([-\d.]+) cm\s")


def drawings(path: Path) -> list[tuple[float, float, float]]:
    """Return the scale and position of everything the page draws somewhere of its own."""
    content = PdfReader(path).pages[0].get_contents()
    assert content is not None
    return [
        (float(scale), float(left), float(bottom))
        for scale, _, left, bottom in DRAWING.findall(content.get_data())
    ]


def widget_corner(field: str, state: str) -> tuple[float, float]:
    for widget in widgets(PdfReader(FORM.path).pages[0]):
        if widget.name == field and state in widget.states:
            return widget.rect.left, widget.rect.bottom
    raise AssertionError(f"No {field} widget for {state}")


def is_drawn_at(path: Path, corner: tuple[float, float]) -> bool:
    return any(
        abs(left - corner[0]) < 1 and abs(bottom - corner[1]) < 1
        for _, left, bottom in drawings(path)
    )


def shown_text(path: Path) -> str:
    return PdfReader(path).pages[0].extract_text()


def problems(error: pytest.ExceptionInfo[TemplateCheckError]) -> list[tuple[ProblemKind, str]]:
    return [(problem.kind, problem.message) for problem in error.value.problems]


def test_filled_form_shows_every_value_and_has_no_fields_left(tmp_path: Path) -> None:
    dest = tmp_path / "form.pdf"

    fill_form(FORM, FormValues(text={"Name": "Pinball Parts Co.", "City": "Peoria"}), dest)

    reader = PdfReader(dest)
    assert reader.get_fields() is None
    assert "/Annots" not in reader.pages[0]
    assert "Pinball Parts Co." in shown_text(dest)
    assert "Peoria" in shown_text(dest)


def test_fields_left_unfilled_show_nothing_not_even_help_text(tmp_path: Path) -> None:
    dest = tmp_path / "form.pdf"

    fill_form(FORM, FormValues(text={"Name": "Pinball Parts Co."}), dest)

    assert "Use your 'Mouse'" not in shown_text(dest)
    assert "Reset" not in shown_text(dest)


def test_chosen_box_is_ticked_and_the_others_are_not(tmp_path: Path) -> None:
    dest = tmp_path / "form.pdf"

    fill_form(FORM, FormValues(choices={"17": "/2"}), dest)

    assert is_drawn_at(dest, widget_corner("17", "/2"))
    assert not is_drawn_at(dest, widget_corner("17", "/1"))


def test_stamp_is_scaled_into_the_bottom_left_of_its_box_keeping_its_shape(
    tmp_path: Path, signature: Path
) -> None:
    dest = tmp_path / "form.pdf"
    # The 300 x 60 signature is limited by the box's height
    box = Box(left=100, bottom=200, right=350, top=224)

    fill_form(FORM, FormValues(stamps=[Stamp("Signature", signature, box)]), dest)

    assert (0.4, 100, 200) in drawings(dest)


def test_stamp_lets_the_form_show_through_its_white(tmp_path: Path, signature: Path) -> None:
    dest = tmp_path / "form.pdf"

    fill_form(FORM, FormValues(stamps=[Stamp("Signature", signature, Box(0, 0, 300, 60))]), dest)

    content = PdfReader(dest).pages[0].get_contents()
    assert content is not None
    assert b"/Multiply gs" in content.get_data()


def test_transparent_parts_of_a_stamp_become_white_paper() -> None:
    clear = Image.new("RGBA", (2, 2), (0, 0, 0, 0))

    assert on_white(clear).getpixel((0, 0)) == (255, 255, 255)


def test_comb_field_takes_one_character_per_box(tmp_path: Path) -> None:
    dest = tmp_path / "form.pdf"

    fill_form(FORM, FormValues(text={"Date": "12012026"}), dest)

    assert "1 2 0 1 2 0 2 6" in shown_text(dest)


def test_revised_form_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    writer = PdfWriter(clone_from=FORM.path)
    for widget in widgets(writer.pages[0]):
        if widget.name == "Email":
            widget.annotation[NameObject("/T")] = TextStringObject("E-mail")
    revised = FormTemplate(tmp_path / "revised.pdf", FORM.fields)
    writer.write(revised.path)
    dest = tmp_path / "form.pdf"

    with pytest.raises(TemplateCheckError) as error:
        fill_form(revised, FormValues(text={"Name": "Pinball Parts Co."}), dest)

    assert problems(error) == [
        (ProblemKind.FIELD, "Form is missing the 'Email' field; it may have been revised"),
        (ProblemKind.FIELD, "Form has an unexpected 'E-mail' field; it may have been revised"),
    ]
    assert not dest.exists()


def test_value_for_a_field_the_form_lacks_is_refused(tmp_path: Path) -> None:
    with pytest.raises(TemplateCheckError) as error:
        fill_form(FORM, FormValues(text={"Nickname": "Flip"}), tmp_path / "form.pdf")

    assert problems(error) == [(ProblemKind.FIELD, "'Nickname' is not a text field")]


def test_text_for_a_checkbox_is_refused(tmp_path: Path) -> None:
    with pytest.raises(TemplateCheckError) as error:
        fill_form(FORM, FormValues(text={"17": "yes"}), tmp_path / "form.pdf")

    assert problems(error) == [(ProblemKind.FIELD, "'17' is not a text field")]


def test_choice_the_field_lacks_is_refused(tmp_path: Path) -> None:
    with pytest.raises(TemplateCheckError) as error:
        fill_form(FORM, FormValues(choices={"17": "/9"}), tmp_path / "form.pdf")

    assert problems(error) == [(ProblemKind.FIELD, "'17' has no /9 choice")]


# "Name" is 302pt wide at 10pt Helvetica, leaving 298pt for text. "W" is 9.44pt.
@pytest.mark.parametrize(("count", "fits"), [(31, True), (32, False)])
def test_text_must_fit_the_width_of_its_field(tmp_path: Path, count: int, fits: bool) -> None:
    values = FormValues(text={"Name": "W" * count})
    dest = tmp_path / "form.pdf"

    if fits:
        fill_form(FORM, values, dest)
        assert "W" * count in shown_text(dest)
    else:
        with pytest.raises(TemplateCheckError) as error:
            fill_form(FORM, values, dest)
        assert problems(error) == [
            (ProblemKind.OVERFLOW, f"Too long for the 'Name' field: {'W' * count}")
        ]


def test_text_longer_than_the_field_allows_is_refused(tmp_path: Path) -> None:
    with pytest.raises(TemplateCheckError) as error:
        fill_form(FORM, FormValues(text={"Zip": "60007-1234"}), tmp_path / "form.pdf")

    assert problems(error) == [(ProblemKind.OVERFLOW, "'Zip' holds 5 characters: 60007-1234")]


def test_text_the_font_cant_show_is_refused(tmp_path: Path) -> None:
    with pytest.raises(TemplateCheckError) as error:
        fill_form(FORM, FormValues(text={"City": "Łódź"}), tmp_path / "form.pdf")

    assert problems(error) == [(ProblemKind.FIELD, "'City' can't show 'Łź': Łódź")]


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_text_is_refused(tmp_path: Path, blank: str) -> None:
    with pytest.raises(TemplateCheckError) as error:
        fill_form(FORM, FormValues(text={"Name": blank}), tmp_path / "form.pdf")

    assert problems(error) == [(ProblemKind.FIELD, "'Name' is blank")]


def test_missing_stamp_is_refused_along_with_other_problems(tmp_path: Path) -> None:
    missing = tmp_path / "signature.png"
    stamp = Stamp("Signature", missing, Box(0, 0, 100, 20))
    values = FormValues(text={"Zip": "600071"}, stamps=[stamp])

    with pytest.raises(TemplateCheckError) as error:
        fill_form(FORM, values, tmp_path / "form.pdf")

    assert problems(error) == [
        (ProblemKind.OVERFLOW, "'Zip' holds 5 characters: 600071"),
        (ProblemKind.IMAGE, f"Signature not found: {missing}"),
    ]


def test_unreadable_stamp_is_refused(tmp_path: Path) -> None:
    broken = tmp_path / "signature.png"
    broken.write_text("not an image")
    stamp = Stamp("Signature", broken, Box(0, 0, 100, 20))

    with pytest.raises(TemplateCheckError) as error:
        fill_form(FORM, FormValues(stamps=[stamp]), tmp_path / "form.pdf")

    assert [kind for kind, _ in problems(error)] == [ProblemKind.IMAGE]
    assert problems(error)[0][1].startswith("Signature can't be read:")


def test_output_that_is_not_a_pdf_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RenderError, match="Output must be a .pdf file"):
        fill_form(FORM, FormValues(), tmp_path / "form.txt")


def test_truncated_stamp_is_refused(tmp_path: Path, signature: Path) -> None:
    # Pillow's verify() passes a truncated JPEG; only decoding it finds the damage
    jpeg = tmp_path / "signature.jpg"
    with Image.open(signature) as image:
        image.save(jpeg)
    truncated = tmp_path / "truncated.jpg"
    truncated.write_bytes(jpeg.read_bytes()[: jpeg.stat().st_size // 2])
    stamp = Stamp("Signature", truncated, Box(0, 0, 100, 20))

    with pytest.raises(TemplateCheckError) as error:
        fill_form(FORM, FormValues(stamps=[stamp]), tmp_path / "form.pdf")

    assert [kind for kind, _ in problems(error)] == [ProblemKind.IMAGE]
