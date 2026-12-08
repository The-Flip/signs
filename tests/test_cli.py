from importlib.metadata import version
from pathlib import Path

import pytest
from pypdf import PdfReader
from typer.testing import CliRunner

from signs import cli
from signs.cli import app
from signs.flipfix import KEY_VARIABLE, Machine
from signs.machine_signs import SignRun
from signs.machines import IncompleteMachine
from signs.passes import PassRun
from signs.problems import Problem, ProblemKind, TemplateCheckError

runner = CliRunner()


def test_version_flag_prints_installed_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == version("signs")


def test_render_reports_a_missing_file_and_fails() -> None:
    result = runner.invoke(app, ["render", "no-such-sign.svg"])

    assert result.exit_code == 1
    assert "File not found: no-such-sign.svg" in result.stderr


def test_render_refuses_unknown_file_types() -> None:
    result = runner.invoke(app, ["render", "sign.txt"])

    assert result.exit_code == 1
    assert "Don't know how to render .txt" in result.stderr


def test_check_machines_without_a_key_says_what_to_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_VARIABLE, raising=False)

    result = runner.invoke(app, ["check-machines"])

    assert result.exit_code == 1
    assert KEY_VARIABLE in result.stderr


def write_machine_data(tmp_path: Path) -> str:
    path = tmp_path / "machines.csv"
    path.write_text("asset_id,MainText\nM0001,Written\n")
    return str(path)


def test_check_machines_passes_when_the_floor_is_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    machines = [Machine("M0001", "Ballyhoo", "Museum")]
    monkeypatch.setattr(cli, "fetch_machines", lambda: machines)

    result = runner.invoke(app, ["check-machines", "--data", write_machine_data(tmp_path)])

    assert result.exit_code == 0
    assert "1 of 1 floor machines are ready for a sign" in result.stdout


def test_check_machines_lists_incomplete_machines_and_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    machines = [Machine("M0001", "Ballyhoo", "Museum"), Machine("M0002", "Carom", "Museum")]
    monkeypatch.setattr(cli, "fetch_machines", lambda: machines)

    result = runner.invoke(app, ["check-machines", "--data", write_machine_data(tmp_path)])

    assert result.exit_code == 1
    assert "M0002 Carom: no row in the machine data" in result.stdout


def test_render_machines_refuses_a_bad_output_before_reading_flipfix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(KEY_VARIABLE, raising=False)
    template = tmp_path / "template.sla"
    template.touch()

    result = runner.invoke(app, ["render-machines", "--template", str(template), "-o", "x.txt"])

    assert result.exit_code == 1
    assert "Output must be a .pdf file" in result.stderr


def test_render_machines_refuses_a_template_it_cannot_fill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(KEY_VARIABLE, raising=False)

    result = runner.invoke(app, ["render-machines", "--template", "sign.svg"])

    assert result.exit_code == 1
    assert "need a Scribus template" in result.stderr


def test_render_machines_reports_the_run_and_fails_if_anything_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = Machine("M0001", "Ballyhoo", "Museum")
    incomplete = IncompleteMachine(Machine("M0002", "Carom", "Museum"), "no main text")
    run = SignRun([machine], [], [incomplete])
    monkeypatch.setattr(cli, "print_machine_signs", lambda *_: run)
    output = str(tmp_path / "signs.pdf")

    result = runner.invoke(app, ["render-machines", "--template", "t.sla", "-o", output])

    assert result.exit_code == 1
    assert "M0002 Carom: no main text" in result.stdout
    assert f"Wrote 1 sign to {output}" in result.stdout


def test_render_machines_passes_when_every_sign_prints(monkeypatch: pytest.MonkeyPatch) -> None:
    run = SignRun([Machine("M0001", "Ballyhoo", "Museum")], [], [])
    monkeypatch.setattr(cli, "print_machine_signs", lambda *_: run)

    result = runner.invoke(app, ["render-machines", "--template", "t.sla"])

    assert result.exit_code == 0


def write_purchaser(tmp_path: Path, signature: Path, email: str = "hello@example.org") -> str:
    path = tmp_path / "purchaser.toml"
    path.write_text(
        'name = "The Flip"\naddress = "1 Museum Row"\ncity = "Chicago"\nstate = "IL"\n'
        'zip = "60640"\naccount_id = "4619-9810"\nsigner = "William Pietri"\n'
        f'email = "{email}"\nphone = "(312) 555-0100"\nsignature = "{signature}"\n'
    )
    return str(path)


SELLER_OPTIONS = ["--name", "Pinball Parts Co.", "--address", "1 Flipper Way"]
SELLER_OPTIONS += ["--city", "Peoria", "--zip", "61602"]


def test_crt_61_writes_a_signed_certificate(tmp_path: Path, signature: Path) -> None:
    dest = tmp_path / "certificate.pdf"

    result = runner.invoke(
        app,
        [
            "crt-61",
            *SELLER_OPTIONS,
            "--purchaser",
            write_purchaser(tmp_path, signature),
            "-o",
            str(dest),
        ],
    )

    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == f"Wrote {dest}"
    assert "Pinball Parts Co." in PdfReader(dest).pages[0].extract_text()


def test_crt_61_lists_every_problem_and_writes_nothing(tmp_path: Path) -> None:
    missing = tmp_path / "signature.png"
    dest = tmp_path / "certificate.pdf"
    options = [*SELLER_OPTIONS, "--zip", "60007-1234"]

    result = runner.invoke(
        app,
        ["crt-61", *options, "--purchaser", write_purchaser(tmp_path, missing), "-o", str(dest)],
    )

    assert result.exit_code == 1
    assert "'Zip' holds 5 characters: 60007-1234" in result.stderr
    assert f"Signature not found: {missing}" in result.stderr
    assert not dest.exists()


def test_crt_61_refuses_unfinished_purchaser_details(tmp_path: Path, signature: Path) -> None:
    result = runner.invoke(
        app,
        [
            "crt-61",
            *SELLER_OPTIONS,
            "--purchaser",
            write_purchaser(tmp_path, signature, email="TODO"),
        ],
    )

    assert result.exit_code == 1
    assert "email is not filled in" in result.stderr


PASS_TEMPLATE = Path(__file__).parent / "fixtures" / "pass.svg"


def test_passes_refuses_a_bad_counter_and_writes_nothing(tmp_path: Path) -> None:
    output = tmp_path / "passes.pdf"
    counter = tmp_path / "passes.toml"
    counter.write_text("next_serial = -5\n")

    result = runner.invoke(
        app,
        ["passes", "--sheets", "1", "--template", str(PASS_TEMPLATE), "--counter", str(counter)]
        + ["-o", str(output)],
    )

    assert result.exit_code == 1
    assert "needs next_serial set to a whole number" in result.stderr
    assert not output.exists()


def test_passes_reads_the_counter_named_in_the_environment(tmp_path: Path) -> None:
    counter = tmp_path / "passes.toml"
    counter.write_text("next_serial = -5\n")

    result = runner.invoke(
        app,
        ["passes", "--sheets", "1", "--template", str(PASS_TEMPLATE)],
        env={"SIGNS_PASS_COUNTER": str(counter)},
    )

    assert result.exit_code == 1
    assert f"{counter} needs next_serial" in result.stderr


def test_passes_needs_at_least_one_sheet() -> None:
    result = runner.invoke(app, ["passes", "--sheets", "0", "--template", str(PASS_TEMPLATE)])

    assert result.exit_code == 2


def test_passes_lists_template_problems_and_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> None:
        raise TemplateCheckError([Problem(ProblemKind.FONT, "Font not available: Courier")])

    monkeypatch.setattr(cli, "print_passes", refuse)

    result = runner.invoke(app, ["passes", "--sheets", "1", "--template", str(PASS_TEMPLATE)])

    assert result.exit_code == 1
    assert "Font not available: Courier" in result.stderr
    assert "put licensed ones in" in result.stderr


def test_passes_says_which_serials_it_wrote(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "print_passes", lambda *_: PassRun(1, range(9, 17)))

    result = runner.invoke(app, ["passes", "--sheets", "1", "--template", str(PASS_TEMPLATE)])

    assert result.exit_code == 0
    assert "Wrote 1 sheet of passes 000009 to 000016 to passes.pdf" in result.stdout
