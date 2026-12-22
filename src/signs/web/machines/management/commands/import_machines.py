from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from signs.problems import MachineDataError
from signs.web.machines.importing import import_signs


class Command(BaseCommand):
    help = "Import machine sign content from a CSV, such as data/machines.csv."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("path", type=Path)
        parser.add_argument(
            "--replace", action="store_true", help="Overwrite signs that already have content."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            result = import_signs(options["path"], replace=options["replace"])
        except MachineDataError as error:
            raise CommandError(str(error)) from error
        for asset_id, messages in result.problems.items():
            for message in messages:
                self.stderr.write(f"{asset_id}: {message}")
        self.stdout.write(
            f"Imported {len(result.saved)} signs; {len(result.unchanged)} were already the same."
        )
