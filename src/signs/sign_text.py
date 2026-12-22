"""What a machine sign says, checked without any template.

`MainText` is markdown limited to `*italic*`, `**bold**`, `***bold italic***` and blank
lines between paragraphs, with `\\` escaping a literal `*` or `\\`. Each `InfoN` that
isn't blank needs its `HeadingN`. Filling a template and editing a sign both check
these rules here, so an edit that would stop a sign printing is refused when it's made.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from signs.problems import SignTextError

INFO_COLUMN = re.compile(r"Info(\d+)")
PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
INLINE_MARKDOWN = re.compile(r"(\*{1,3})((?:\\[*\\]|[^*\\])+)\1|((?:\\[*\\]|[^*\\])+)")
ESCAPED_CHARACTER = re.compile(r"\\([*\\])")
MAIN_TEXT = "MainText"


@dataclass(frozen=True)
class Run:
    """Text that shares one style."""

    text: str
    bold: bool = False
    italic: bool = False


def parse_markdown(text: str) -> list[list[Run]]:
    """Split the sign's limited markdown into paragraphs of styled runs."""
    unified = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    return [parse_paragraph(paragraph) for paragraph in PARAGRAPH_BREAK.split(unified)]


def parse_paragraph(text: str) -> list[Run]:
    if "\n" in text:
        raise SignTextError(f"Main text needs a blank line between paragraphs: {text[:40]}")
    runs = []
    position = 0
    while position < len(text):
        found = INLINE_MARKDOWN.match(text, position)
        if found is None:
            raise SignTextError(f"Unmatched markup in main text: {text[position : position + 40]}")
        marks, styled, plain = found.groups()
        content = ESCAPED_CHARACTER.sub(r"\1", styled or plain)
        stars = len(marks or "")  # One is italic, two is bold, three is both
        runs.append(Run(content, bold=stars >= 2, italic=stars in (1, 3)))
        position = found.end()
    return runs


@dataclass(frozen=True)
class TextProblem:
    """Why a sign couldn't be printed, and the column to fix."""

    column: str
    message: str


def info_numbers(content: Mapping[str, str]) -> list[int]:
    """The numbers of the `InfoN` columns, in order."""
    return sorted(int(found[1]) for found in map(INFO_COLUMN.fullmatch, content) if found)


def headingless_info(content: Mapping[str, str]) -> list[int]:
    """The numbers of the `InfoN` that say something, but whose `HeadingN` doesn't."""
    return [
        number
        for number in info_numbers(content)
        if content[f"Info{number}"].strip() and not content.get(f"Heading{number}", "").strip()
    ]


def heading_pairs(content: Mapping[str, str]) -> list[dict[str, str]]:
    """Return each heading with its info, in number order, skipping pairs with no info."""
    if missing := headingless_info(content):
        raise SignTextError(f"Info{missing[0]} has no heading")
    return [
        {"Heading": content[f"Heading{number}"], "Info": content[f"Info{number}"]}
        for number in info_numbers(content)
        if content[f"Info{number}"].strip()
    ]


def sign_text_problems(content: Mapping[str, str]) -> list[TextProblem]:
    """Every reason this content couldn't be printed, whatever the template."""
    problems = []
    try:
        parse_markdown(content.get(MAIN_TEXT, ""))
    except SignTextError as error:
        problems.append(TextProblem(MAIN_TEXT, str(error)))
    for number in headingless_info(content):
        problems.append(TextProblem(f"Heading{number}", f"Info{number} has no heading"))
    return problems
