"""Errors and check results shared across the app."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


class ProblemKind(StrEnum):
    """What went wrong. The Scribus script can't import this, so it repeats these values."""

    EXPIRY = "expiry"
    FIELD = "field"
    FONT = "font"
    GROUP = "group"
    IMAGE = "image"
    LAYOUT = "layout"
    OVERFLOW = "overflow"
    REFERENCE = "reference"
    SERIAL = "serial"


@dataclass(frozen=True)
class Problem:
    """Something in a template that would make the printed sign wrong."""

    kind: ProblemKind
    message: str


class FormDataError(Exception):
    """The data to fill a form with could not be read."""


class MachineDataError(Exception):
    """Machine data could not be read."""


class PassDataError(Exception):
    """The pass serial counter and run log could not be read or written, or refused a run."""


class RenderError(Exception):
    """Rendering could not be carried out."""


class SignTextError(RenderError):
    """A sign's content can't be printed as written, whatever the template."""


class TemplateCheckError(RenderError):
    """Rendering was refused because the template failed its checks."""

    def __init__(self, problems: Sequence[Problem]) -> None:
        super().__init__(f"{len(problems)} problem(s) found")
        self.problems = list(problems)
