import pytest

from signs.problems import SignTextError
from signs.sign_text import (
    Run,
    TextProblem,
    heading_pairs,
    parse_markdown,
    sign_text_problems,
)


@pytest.mark.parametrize(
    ("text", "runs"),
    [
        ("plain", [Run("plain")]),
        ("a *b* c", [Run("a "), Run("b", italic=True), Run(" c")]),
        ("**b**", [Run("b", bold=True)]),
        ("***b***", [Run("b", bold=True, italic=True)]),
        (r"5 \* 5 \\ 2", [Run(r"5 * 5 \ 2")]),
    ],
)
def test_parses_inline_markdown(text: str, runs: list[Run]) -> None:
    assert parse_markdown(text) == [runs]


def test_blank_line_separates_paragraphs() -> None:
    assert parse_markdown("One\n\nTwo") == [[Run("One")], [Run("Two")]]


@pytest.mark.parametrize("text", ["a *b", "**b*", "b*", "trailing \\"])
def test_unmatched_markup_is_refused(text: str) -> None:
    with pytest.raises(SignTextError, match="Unmatched markup"):
        parse_markdown(text)


def test_info_without_a_heading_is_refused() -> None:
    with pytest.raises(SignTextError, match="Info3 has no heading"):
        heading_pairs({"Heading3": " ", "Info3": "Nobody"})


def test_info_with_no_heading_column_is_refused() -> None:
    with pytest.raises(SignTextError, match="Info3 has no heading"):
        heading_pairs({"Info3": "Nobody"})


def test_heading_pairs_follow_their_numbers() -> None:
    content = {"Heading10": "Last", "Info10": "y", "Heading2": "First", "Info2": "x"}

    assert [pair["Heading"] for pair in heading_pairs(content)] == ["First", "Last"]


@pytest.mark.parametrize("text", [r"C:\temp", r"5\x"])
def test_only_documented_escapes_are_allowed(text: str) -> None:
    with pytest.raises(SignTextError, match="Unmatched markup"):
        parse_markdown(text)


@pytest.mark.parametrize("text", ["One\r\n\r\nTwo", "One\n\n\nTwo", "One\n \nTwo"])
def test_any_blank_line_separates_paragraphs(text: str) -> None:
    assert parse_markdown(text) == [[Run("One")], [Run("Two")]]


def test_single_line_break_in_main_text_is_refused() -> None:
    with pytest.raises(SignTextError, match="blank line between paragraphs"):
        parse_markdown("One\nTwo")


def test_printable_content_has_no_problems() -> None:
    content = {"MainText": "One *two*\n\nThree", "Heading1": "Design by", "Info1": "Ray"}
    assert sign_text_problems(content) == []


def test_every_problem_with_content_is_reported() -> None:
    content = {"MainText": "One *two", "Heading1": "", "Info1": "Ray"}
    assert sign_text_problems(content) == [
        TextProblem("MainText", "Unmatched markup in main text: *two"),
        TextProblem("Heading1", "Info1 has no heading"),
    ]
