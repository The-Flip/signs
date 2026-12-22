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


def heading_pairs(content: Mapping[str, str]) -> list[dict[str, str]]:
    """Return each heading with its info, in number order, skipping pairs with no info."""
    numbers = sorted(int(found[1]) for found in map(INFO_COLUMN.fullmatch, content) if found)
    pairs = []
    for number in numbers:
        info = content[f"Info{number}"]
        heading = content.get(f"Heading{number}", "")
        if info.strip() and not heading.strip():
            raise SignTextError(f"Info{number} has no heading")
        if info.strip():
            pairs.append({"Heading": heading, "Info": info})
    return pairs


def sign_text_problems(content: Mapping[str, str]) -> list[str]:
    """Every reason this content couldn't be printed, whatever the template."""
    problems = []
    try:
        parse_markdown(content.get(MAIN_TEXT, ""))
    except SignTextError as error:
        problems.append(str(error))
    try:
        heading_pairs(content)
    except SignTextError as error:
        problems.append(str(error))
    return problems
