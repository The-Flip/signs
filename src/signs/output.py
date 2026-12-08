"""Check, join and write finished PDFs into place."""

import shutil
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PyPdfError

from signs.problems import RenderError


def check_output(source: Path, dest: Path) -> None:
    """Refuse an output path before any work is done."""
    if dest.is_dir():
        raise RenderError(f"Output path is a directory: {dest}")
    if not dest.parent.is_dir():
        raise RenderError(f"Output folder doesn't exist: {dest.parent}")
    if dest.suffix.lower() != ".pdf":
        raise RenderError(f"Output must be a .pdf file: {dest}")
    if dest.exists() and dest.samefile(source):
        raise RenderError(f"Output would replace the template: {dest}")


@contextmanager
def replacing(dest: Path) -> Iterator[Path]:
    """Yield a path to write a new `dest` at, then put it in place in one step.

    If the writing fails, `dest` is left as it was, with nothing half-written beside it.
    """
    with TemporaryDirectory(dir=dest.parent, prefix=f".{dest.name}.") as work:
        unfinished = Path(work) / dest.name
        yield unfinished
        unfinished.replace(dest)


def publish(staged: Path, dest: Path) -> None:
    """Put a finished PDF in place in one step, so a failed copy can't leave half a sign."""
    try:
        with replacing(dest) as unfinished:
            shutil.copyfile(staged, unfinished)
    except OSError as error:
        raise RenderError(f"Could not write {dest}: {error}") from error


def check_one_page(pdf: Path) -> None:
    """Refuse a PDF that would knock the pages after it out of step."""
    try:
        pages = len(PdfReader(pdf).pages)
    except (PyPdfError, OSError) as error:
        raise RenderError(f"Can't read rendered PDF: {error}") from error
    if pages != 1:
        raise RenderError(f"Rendered PDF has {pages} pages, not one")


def join_pdfs(pdfs: Iterable[Path], dest: Path) -> None:
    writer = PdfWriter()
    try:
        for pdf in pdfs:
            writer.append(pdf)
        writer.write(dest)
    except (PyPdfError, OSError) as error:
        raise RenderError(f"Could not join the pages: {error}") from error
