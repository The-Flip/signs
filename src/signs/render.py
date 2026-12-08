"""Render sign templates to PDF."""

from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from signs.fonts import font_environment, licensed_font_dir
from signs.inkscape_export import export_svg
from signs.output import check_output, publish
from signs.problems import Problem, ProblemKind, RenderError
from signs.scribus_export import export_sla

EXPORTERS = {".svg": export_svg, ".sla": export_sla}


def describe_problems(problems: Sequence[Problem]) -> list[str]:
    """Return what to tell a person about failed checks, including how to fix fonts."""
    lines = [problem.message for problem in problems]
    if any(problem.kind is ProblemKind.FONT for problem in problems):
        lines.append(
            f"Install missing fonts on this computer, or put licensed ones in {licensed_font_dir()}"
        )
    return lines


def render(source: Path, dest: Path) -> None:
    """Render a template to a PDF at `dest`, or raise without writing anything there."""
    exporter = EXPORTERS.get(source.suffix.lower())
    if exporter is None:
        raise RenderError(f"Don't know how to render {source.suffix or source.name} files")
    if not source.is_file():
        raise RenderError(f"File not found: {source}")
    check_output(source, dest)

    with font_environment() as env, TemporaryDirectory(prefix="signs-render-") as work:
        staged = Path(work) / "sign.pdf"
        exporter(source, staged, env)
        publish(staged, dest)
