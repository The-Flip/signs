"""Render a sign for each machine and join them into one PDF, or preview one sign."""

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from signs.content_api import read_sign_content
from signs.flipfix import Machine, fetch_machines
from signs.machines import (
    IncompleteMachine,
    PlannedSign,
    SignContent,
    SignPlan,
    describe_incomplete,
    plan_signs,
)
from signs.output import check_one_page, check_output, join_pdfs, publish
from signs.problems import RenderError, TemplateCheckError
from signs.render import render
from signs.sla_fill import fill_template

TEMPLATE_VARIABLE = "SIGNS_MACHINE_TEMPLATE"


@dataclass(frozen=True)
class FailedSign:
    machine: Machine
    messages: list[str]


@dataclass(frozen=True)
class SignRun:
    printed: list[Machine]
    failed: list[FailedSign]
    incomplete: list[IncompleteMachine]

    @property
    def is_clean(self) -> bool:
        return bool(self.printed) and not self.failed and not self.incomplete


def render_content(content: SignContent, template: Path, filled: Path) -> Path:
    """Fill the template at `filled` and render it beside it, returning the checked PDF."""
    pdf = filled.with_suffix(".pdf")
    fill_template(template, content, filled)
    render(filled, pdf)
    check_one_page(pdf)
    return pdf


def render_sign(sign: PlannedSign, template: Path, work: Path) -> Path:
    """Render one machine's sign, returning its PDF."""
    return render_content(sign.content, template, work / f"{sign.machine.asset_id}.sla")


def require_machine_template(template: Path) -> None:
    """Raise unless `template` is a Scribus file that exists."""
    if template.suffix.lower() != ".sla" or not template.is_file():
        raise RenderError(f"Machine signs need a Scribus template, but found: {template}")


def preview_sign(content: SignContent, template: Path) -> bytes:
    """Render one sign's content, saved or not, and return its PDF.

    The same checks as printing apply, so a preview never hides a problem.
    """
    require_machine_template(template)
    with TemporaryDirectory(prefix="signs-preview-") as work:
        return render_content(content, template, Path(work) / "sign.sla").read_bytes()


def render_signs(plan: SignPlan, template: Path, dest: Path) -> SignRun:
    """Write one PDF of every sign that passes its checks, and report the rest."""
    pdfs: dict[Machine, Path] = {}
    failed = []
    with TemporaryDirectory(prefix="signs-machines-") as work:
        for sign in plan.signs:
            try:
                pdfs[sign.machine] = render_sign(sign, template, Path(work))
            except TemplateCheckError as error:
                messages = [problem.message for problem in error.problems]
                failed.append(FailedSign(sign.machine, messages))
            except RenderError as error:
                failed.append(FailedSign(sign.machine, [str(error)]))
        if pdfs:
            joined = Path(work) / "joined.pdf"
            join_pdfs(pdfs.values(), joined)
            publish(joined, dest)
    return SignRun(list(pdfs), failed, plan.incomplete)


def print_machine_signs(
    template: Path, dest: Path, data: Path | None = None, asset_ids: Iterable[str] = ()
) -> SignRun:
    """Print the named machines' signs, or everything ready on the floor, into one PDF.

    Content comes from the web app, or from the CSV at `data` if given.
    """
    require_machine_template(template)
    check_output(template, dest)
    content = read_sign_content(data)
    return render_signs(plan_signs(fetch_machines(), content, asset_ids), template, dest)


def describe_run(run: SignRun, dest: Path) -> list[str]:
    """Return what to tell a person about a run."""
    failures = [
        f"{sign.machine.asset_id} {sign.machine.name}: {message}"
        for sign in run.failed
        for message in sign.messages
    ]
    count = len(run.printed)
    outcome = (
        f"Wrote {count} sign{'' if count == 1 else 's'} to {dest}"
        if run.printed
        else f"No signs printed, so {dest} wasn't changed"
    )
    return [*describe_incomplete(run.incomplete), *failures, outcome]
