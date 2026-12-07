"""Write finished PDFs into place."""

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from signs.problems import RenderError


def check_output(source: Path, dest: Path) -> None:
    """Refuse an output path before any work is done."""
    if dest.is_dir():
        raise RenderError(f"Output path is a directory: {dest}")
    if dest.suffix.lower() != ".pdf":
        raise RenderError(f"Output must be a .pdf file: {dest}")
    if dest.exists() and dest.samefile(source):
        raise RenderError(f"Output would replace the template: {dest}")


def publish(staged: Path, dest: Path) -> None:
    """Put a finished PDF in place in one step, so a failed copy can't leave half a sign."""
    try:
        with TemporaryDirectory(dir=dest.parent, prefix=f".{dest.name}.") as work:
            unfinished = Path(work) / dest.name
            shutil.copyfile(staged, unfinished)
            unfinished.replace(dest)
    except OSError as error:
        raise RenderError(f"Could not write {dest}: {error}") from error
