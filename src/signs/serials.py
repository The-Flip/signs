"""Hand out pass serials, and log every run, so no serial is printed twice.

A counter holds the serial after the last one handed out, which only ever moves
forward, and a record of each run. The web app keeps it in its database; this module
says what any counter must do, and reads the file the CLI kept it in, to import it.
"""

import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import NamedTuple, Protocol

from signs.problems import PassDataError

SERIAL_DIGITS = 6
LAST_SERIAL = 10**SERIAL_DIGITS - 1
LEDGER_KEYS = {"next_serial", "runs"}


class RunKey(NamedTuple):
    """A key of a logged run: the type its value must have, described for a person."""

    kind: type
    description: str
    optional: bool = False


RUN_KEYS = {
    "first": RunKey(int, "a whole number"),
    "last": RunKey(int, "a whole number"),
    "expires": RunKey(date, "a date, such as 2028-01-31"),
    "for": RunKey(str, "text"),
    "printed_at": RunKey(datetime, "a date and time"),
    "message": RunKey(str, "text", optional=True),
    "reprint": RunKey(bool, "true or false", optional=True),
}


@dataclass(frozen=True)
class PassRun:
    """One run of passes, as logged."""

    serials: range
    expires: date
    recipient: str
    printed_at: datetime
    message: str | None = None
    reprint: bool = False


@dataclass(frozen=True)
class Ledger:
    """The next serial to hand out, and every run logged so far."""

    next_serial: int
    runs: tuple[PassRun, ...] = ()

    def expiry_of(self, serials: range) -> date | None:
        """Return the date these serials were last printed with, or None if the log can't say.

        The log can only say if every serial is in a logged run, and their latest runs all
        have one date. Runs are logged in the order they were printed.
        """
        dates = set()
        for serial in serials:
            latest = next((run for run in reversed(self.runs) if serial in run.serials), None)
            if latest is None:
                return None
            dates.add(latest.expires)
        return dates.pop() if len(dates) == 1 else None


class SerialCounter(Protocol):
    """Where serials and the run log are kept.

    `reserve` must log the run and advance the counter in one step, holding off other
    runs meanwhile, and must refuse if the ledger isn't `read_at_start` any more:
    `logged()` says what it becomes, or refuses.
    """

    def read(self) -> Ledger: ...

    def reserve(self, run: PassRun, read_at_start: Ledger) -> None: ...


def logged(current: Ledger, run: PassRun, read_at_start: Ledger) -> Ledger:
    """The ledger once this run is logged, which a reprint may already be behind.

    Refuses if the ledger has changed since this run read it, since another run may
    then have printed the same serials.
    """
    if current != read_at_start:
        raise PassDataError(
            "The serial counter changed during this run, so another run may have used the "
            "same serials. Nothing was printed; try again"
        )
    return Ledger(max(current.next_serial, run.serials.stop), (*current.runs, run))


def format_serial(serial: int) -> str:
    """Zero-pad a serial, so every pass shows the same number of digits."""
    return f"{serial:0{SERIAL_DIGITS}d}"


def allocate_serials(first: int, count: int) -> range:
    """Return `count` serials from `first`, refusing any too long to print."""
    if count < 1:
        raise ValueError(f"Can't allocate {count} serials")
    serials = range(first, first + count)
    if first < 0 or serials[-1] > LAST_SERIAL:
        raise PassDataError(
            f"Serials {first} to {serials[-1]} don't fit in {SERIAL_DIGITS} digits, "
            f"which run from 0 to {LAST_SERIAL}"
        )
    return serials


def refuse_unknown_keys(table: dict[str, object], known: Iterable[str], where: str) -> None:
    """Refuse keys the program never wrote, which importing would drop."""
    unknown = sorted(table.keys() - set(known))
    if unknown:
        raise PassDataError(f"{where} doesn't know {', '.join(unknown)}")


def parse_run(table: object, counter: Path, number: int) -> PassRun:
    """Read one logged run, refusing one with a key missing or of the wrong type."""
    if not isinstance(table, dict):
        raise PassDataError(f"Run {number} in {counter} isn't a table")
    refuse_unknown_keys(table, RUN_KEYS.keys(), f"Run {number} in {counter}")
    for key, expected in RUN_KEYS.items():
        if expected.optional and key not in table:
            continue
        # `type is`, since bool is an int and a datetime is a date, but neither will do
        if type(table.get(key)) is not expected.kind:
            raise PassDataError(f"Run {number} in {counter} needs {key} as {expected.description}")
    if table["printed_at"].tzinfo is None:
        # Without its offset, a time can't be placed among runs printed since
        raise PassDataError(f"Run {number} in {counter} needs printed_at with its UTC offset")
    if table["last"] < table["first"]:
        raise PassDataError(f"Run {number} in {counter} ends before it starts")
    return PassRun(
        serials=range(table["first"], table["last"] + 1),
        expires=table["expires"],
        recipient=table["for"],
        printed_at=table["printed_at"],
        message=table.get("message"),
        reprint=table.get("reprint", False),
    )


def read_ledger_file(counter: Path) -> Ledger:
    """Read the counter file the CLI kept, such as data/passes.toml, refusing a bad one."""
    try:
        data = tomllib.loads(counter.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise PassDataError(f"Can't read serial counter {counter}: {error}") from error
    refuse_unknown_keys(data, LEDGER_KEYS, str(counter))
    next_serial = data.get("next_serial")
    # bool is a subclass of int, and `next_serial = true` isn't a serial
    if type(next_serial) is not int or next_serial < 0:
        raise PassDataError(f"{counter} needs next_serial set to a whole number, 0 or more")
    runs = data.get("runs", [])
    if not isinstance(runs, list):
        raise PassDataError(f"{counter} needs runs as a list of tables")
    logged = tuple(parse_run(table, counter, number) for number, table in enumerate(runs, start=1))
    last_logged = max((run.serials[-1] for run in logged), default=-1)
    # Behind its log, the counter would hand out logged serials again
    if next_serial <= last_logged:
        raise PassDataError(
            f"In {counter}, next_serial is {next_serial}, but serials up to {last_logged} "
            "are logged. Set it after the last serial printed"
        )
    return Ledger(next_serial, logged)
