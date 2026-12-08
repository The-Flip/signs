from pathlib import Path

import pytest

from signs.fonts import LICENSED_FONT_DIR_VARIABLE
from signs.problems import Problem, ProblemKind, RenderError
from signs.render import describe_problems, render
from signs.scribus_export import parse_report


def test_unknown_file_type_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RenderError, match=r"Don't know how to render \.txt"):
        render(Path("sign.txt"), tmp_path / "sign.pdf")


def test_missing_source_is_reported(tmp_path: Path) -> None:
    with pytest.raises(RenderError, match="File not found"):
        render(tmp_path / "absent.svg", tmp_path / "sign.pdf")


def test_directory_as_output_is_refused(tmp_path: Path) -> None:
    source = tmp_path / "sign.svg"
    source.write_text("<svg/>")

    with pytest.raises(RenderError, match="Output path is a directory"):
        render(source, tmp_path)


def test_output_in_a_missing_folder_is_refused(tmp_path: Path) -> None:
    source = tmp_path / "sign.svg"
    source.write_text("<svg/>")

    with pytest.raises(RenderError, match="Output folder doesn't exist"):
        render(source, tmp_path / "typo" / "sign.pdf")


def test_output_that_is_not_a_pdf_is_refused_leaving_the_template_alone(tmp_path: Path) -> None:
    source = tmp_path / "sign.svg"
    source.write_text("<svg/>")

    with pytest.raises(RenderError, match="Output must be a .pdf file"):
        render(source, source)

    assert source.read_text() == "<svg/>"


def test_output_backing_a_symlinked_template_is_refused(tmp_path: Path) -> None:
    template = tmp_path / "sign.svg.pdf"
    template.write_text("<svg/>")
    link = tmp_path / "sign.svg"
    link.symlink_to(template)

    with pytest.raises(RenderError, match="would replace the template"):
        render(link, template)

    assert template.read_text() == "<svg/>"


def test_font_problems_say_how_to_get_the_font(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(LICENSED_FONT_DIR_VARIABLE, str(tmp_path))
    problem = Problem(ProblemKind.FONT, "Font not available: Arial")

    assert describe_problems([problem]) == [
        problem.message,
        f"Install missing fonts on this computer, or put licensed ones in {tmp_path}",
    ]


def test_other_problems_get_no_font_advice() -> None:
    problem = Problem(ProblemKind.IMAGE, "Image not found: logo.png")

    assert describe_problems([problem]) == [problem.message]


def test_unknown_problem_kind_in_scribus_report_gives_a_clear_error() -> None:
    with pytest.raises(RenderError, match="unreadable report"):
        parse_report('[{"kind": "fnot", "message": "Font not available: Arial"}]')


def test_unreadable_scribus_report_gives_a_clear_error() -> None:
    with pytest.raises(RenderError, match="unreadable report"):
        parse_report('[{"kind": "fo')


def test_parses_scribus_report() -> None:
    report = '[{"kind": "font", "message": "Font not available: Arial"}]'

    assert parse_report(report) == [Problem(ProblemKind.FONT, "Font not available: Arial")]
