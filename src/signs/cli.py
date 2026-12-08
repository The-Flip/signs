"""Command-line interface for signs."""

from datetime import date
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

import typer

from signs.crt61 import Seller, default_output, fill_crt61, load_purchaser
from signs.flipfix import fetch_machines
from signs.machine_signs import describe_run, print_machine_signs
from signs.machines import check_floor, describe_floor, load_sign_content
from signs.passes import describe_passes, print_passes
from signs.problems import (
    FormDataError,
    MachineDataError,
    PassDataError,
    RenderError,
    TemplateCheckError,
)
from signs.render import describe_problems, render

app = typer.Typer(no_args_is_help=True)


def print_version(requested: bool) -> None:
    if requested:
        typer.echo(version("signs"))
        raise typer.Exit


@app.callback()
def main(
    show_version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=print_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Manage and print the museum's signs."""


@app.command("render")
def render_sign(
    source: Annotated[Path, typer.Argument(help="Template to render (.svg or .sla).")],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="PDF to write. Defaults to SOURCE's name, here."),
    ] = None,
) -> None:
    """Render a template to PDF, refusing if its checks fail."""
    dest = output or Path(f"{source.stem}.pdf")
    try:
        render(source, dest)
    except TemplateCheckError as error:
        for line in describe_problems(error.problems):
            typer.echo(line, err=True)
        raise typer.Exit(1) from error
    except RenderError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(f"Wrote {dest}")


@app.command("check-machines")
def check_machines(
    data: Annotated[Path, typer.Option(help="CSV of machine sign content.")] = Path(
        "data/machines.csv"
    ),
) -> None:
    """List floor machines that aren't ready for a sign."""
    try:
        content = load_sign_content(data)
        report = check_floor(fetch_machines(), content)
    except MachineDataError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    for line in describe_floor(report):
        typer.echo(line)
    if not report.is_clean:
        raise typer.Exit(1)


@app.command("render-machines")
def render_machines(
    template: Annotated[
        Path,
        typer.Option(envvar="SIGNS_MACHINE_TEMPLATE", help="Scribus template for these signs."),
    ],
    asset_ids: Annotated[
        list[str] | None,
        typer.Argument(help="Machines to print. Defaults to everything on the floor."),
    ] = None,
    output: Annotated[Path, typer.Option("--output", "-o", help="PDF to write.")] = Path(
        "machine-signs.pdf"
    ),
    data: Annotated[Path, typer.Option(help="CSV of machine sign content.")] = Path(
        "data/machines.csv"
    ),
) -> None:
    """Print machine signs into one PDF, listing any that can't be printed."""
    typer.echo("Rendering signs...")
    try:
        run = print_machine_signs(template, output, data, asset_ids or ())
    except (MachineDataError, RenderError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    for line in describe_run(run, output):
        typer.echo(line)
    if not run.is_clean:
        raise typer.Exit(1)


@app.command("passes")
def passes(
    sheets: Annotated[int, typer.Option(min=1, help="Full sheets of passes to print.")],
    template: Annotated[
        Path,
        typer.Option(
            envvar="SIGNS_PASS_TEMPLATE",
            help="Inkscape template with one pass in the top left ticket.",
        ),
    ],
    output: Annotated[Path, typer.Option("--output", "-o", help="PDF to write.")] = Path(
        "passes.pdf"
    ),
    first: Annotated[
        int | None,
        typer.Option(min=0, help="First serial, to reprint passes. Defaults to the counter's."),
    ] = None,
    counter: Annotated[
        Path,
        typer.Option(envvar="SIGNS_PASS_COUNTER", help="TOML file holding the next serial."),
    ] = Path("data/passes.toml"),
) -> None:
    """Print sheets of passes, each with its own serial, and advance the serial counter."""
    typer.echo("Rendering passes...")
    try:
        run = print_passes(template, output, sheets, counter, first)
    except TemplateCheckError as error:
        for line in describe_problems(error.problems):
            typer.echo(line, err=True)
        raise typer.Exit(1) from error
    except (PassDataError, RenderError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(describe_passes(run, output))


@app.command("crt-61")
def crt_61(
    name: Annotated[str, typer.Option(help="Seller's name.")],
    address: Annotated[str, typer.Option(help="Seller's business address.")],
    city: Annotated[str, typer.Option(help="Seller's city.")],
    zip_code: Annotated[str, typer.Option("--zip", help="Seller's ZIP code.")],
    state: Annotated[str, typer.Option(help="Seller's state.")] = "IL",
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="PDF to write. Defaults to one named for the seller."),
    ] = None,
    purchaser: Annotated[Path, typer.Option(help="The Flip's details as purchaser.")] = Path(
        "data/purchaser.toml"
    ),
) -> None:
    """Fill in a signed Illinois CRT-61 blanket resale certificate for a seller, dated today."""
    seller = Seller(name=name, address=address, city=city, state=state, zip=zip_code)
    today = date.today()
    dest = output or default_output(seller, today)
    try:
        fill_crt61(seller, load_purchaser(purchaser), today, dest)
    except TemplateCheckError as error:
        for line in describe_problems(error.problems):
            typer.echo(line, err=True)
        raise typer.Exit(1) from error
    except (FormDataError, RenderError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(f"Wrote {dest}")
