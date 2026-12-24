"""Bringing sign content in from the CSV that held it before the web app."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from django.db import transaction

from signs.machines import SignContent as SignColumns
from signs.machines import load_sign_content
from signs.problems import MachineDataError
from signs.sign_text import sign_text_problems
from signs.web.machines.editing import EditConflictError, save_sign
from signs.web.machines.models import ASSET_ID_COLUMN, COLUMN_FIELDS, SignContent


@dataclass(frozen=True)
class ImportResult:
    saved: list[str]
    unchanged: list[str]
    problems: dict[str, list[str]]


def import_signs(path: Path, *, replace: bool = False) -> ImportResult:
    """Import every row of the CSV as a revision, all or nothing.

    Signs that already have content are refused unless `replace` is set, so a second
    import can't quietly undo edits made on the web. Content that wouldn't print is
    imported anyway, since it's the content there is, and reported.
    """
    rows = load_sign_content(path)
    check_columns(rows, path)
    note = f"Imported from {path.name}"
    saved: list[str] = []
    unchanged: list[str] = []
    problems: dict[str, list[str]] = {}
    with transaction.atomic():
        # Locked, so an edit on the web can't land between this check and the save.
        versions = dict(
            SignContent.objects.select_for_update()
            .filter(asset_id__in=rows)
            .values_list("asset_id", "version")
        )
        if versions and not replace:
            raise MachineDataError(
                "Signs already have content, so pass --replace to overwrite it: "
                + ", ".join(sorted(versions))
            )
        for asset_id, row in rows.items():
            try:
                revision = save_sign(
                    asset_id, row_values(row), versions.get(asset_id, 0), saved_by=None, note=note
                )
            except EditConflictError as error:
                raise MachineDataError(f"{error}, so nothing was imported; try again") from error
            (saved if revision else unchanged).append(asset_id)
            if found := sign_text_problems(row):
                problems[asset_id] = [problem.message for problem in found]
    return ImportResult(saved, unchanged, problems)


def row_values(row: SignColumns) -> dict[str, str]:
    """A CSV row's values keyed by model field."""
    return {
        COLUMN_FIELDS[column]: value for column, value in row.items() if column != ASSET_ID_COLUMN
    }


def check_columns(rows: Mapping[str, SignColumns], path: Path) -> None:
    """Refuse columns the app has no field for, rather than lose what's in them."""
    columns = {column for row in rows.values() for column in row}
    unknown = columns - COLUMN_FIELDS.keys() - {ASSET_ID_COLUMN}
    if unknown:
        raise MachineDataError(
            f"{path} has columns the app doesn't keep: {', '.join(sorted(unknown))}"
        )
