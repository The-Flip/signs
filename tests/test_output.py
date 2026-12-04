import shutil
from pathlib import Path

import pytest

from signs.output import publish
from signs.problems import RenderError


def test_publish_replaces_the_old_pdf_and_leaves_nothing_else(tmp_path: Path) -> None:
    staged = tmp_path / "staged" / "sign.pdf"
    staged.parent.mkdir()
    staged.write_text("new")
    output = tmp_path / "out"
    output.mkdir()
    (output / "sign.pdf").write_text("old")

    publish(staged, output / "sign.pdf")

    assert [path.read_text() for path in output.iterdir()] == ["new"]


def test_publish_leaves_an_unrelated_temporary_file_alone(tmp_path: Path) -> None:
    staged = tmp_path / "staged.pdf"
    staged.write_text("new")
    unrelated = tmp_path / ".sign.pdf.tmp"
    unrelated.write_text("someone else's")

    publish(staged, tmp_path / "sign.pdf")

    assert unrelated.read_text() == "someone else's"


def test_interrupted_publish_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = tmp_path / "staged" / "sign.pdf"
    staged.parent.mkdir()
    staged.write_text("new")
    output = tmp_path / "out"
    output.mkdir()

    def interrupted_copy(_: Path, unfinished: Path) -> None:
        unfinished.write_text("ne")
        raise KeyboardInterrupt

    monkeypatch.setattr(shutil, "copyfile", interrupted_copy)

    with pytest.raises(KeyboardInterrupt):
        publish(staged, output / "sign.pdf")

    assert list(output.iterdir()) == []


def test_publish_reports_an_unwritable_output(tmp_path: Path) -> None:
    staged = tmp_path / "sign.pdf"
    staged.write_text("new")

    with pytest.raises(RenderError, match="Could not write"):
        publish(staged, tmp_path / "absent" / "sign.pdf")
