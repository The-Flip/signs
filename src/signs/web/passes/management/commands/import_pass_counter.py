from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from signs.problems import PassDataError
from signs.serials import format_serial, read_ledger_file
from signs.web.passes.counting import import_ledger


class Command(BaseCommand):
    help = "Import the CLI's pass serial counter and run log, such as data/passes.toml, once."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("path", type=Path)

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            ledger = read_ledger_file(options["path"])
            import_ledger(ledger)
        except PassDataError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(
            f"Imported {len(ledger.runs)} runs; the next serial is "
            f"{format_serial(ledger.next_serial)}."
        )
