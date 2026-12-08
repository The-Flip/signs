"""Hand out pass serials, and log every run, in one file, so no serial is printed twice.

The file holds the serial after the last one handed out, which only ever moves forward,
and a record of each run. Both are written in one step, so neither can miss a run.
"""

import fcntl
import tomllib
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import NamedTuple

import tomli_w

from signs.output import replacing
from signs.problems import PassDataError

SERIAL_DIGITS = 6
LAST_SERIAL = 10**SERIAL_DIGITS - 1
LEDGER_HEADER = (
    "# Pass serials. `signs passes` advances next_serial and logs each run.\n"
    "# It rewrites this file, so comments added here are lost.\n"
)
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
    """Refuse keys the program doesn't write, which rewriting the file would drop."""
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


def read_ledger(counter: Path) -> Ledger:
    """Return the next serial and logged runs, refusing a missing or unreadable file.

    A missing file isn't taken to mean serial 1, because that would reissue every serial.
    """
    if not counter.exists():
        raise PassDataError(
            f"No serial counter at {counter}. If passes have been printed, use their "
            "counter, since starting again would reissue their serials. "
            "Before the first pass is printed, create it containing `next_serial = 1`"
        )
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


def run_table(run: PassRun) -> dict[str, object]:
    """Return a run as it's logged, leaving out what it doesn't have."""
    table: dict[str, object] = {
        "first": run.serials[0],
        "last": run.serials[-1],
        "expires": run.expires,
        "for": run.recipient,
        "printed_at": run.printed_at,
    }
    if run.message is not None:
        table["message"] = run.message
    if run.reprint:
        table["reprint"] = True
    return table


def write_ledger(counter: Path, ledger: Ledger) -> None:
    """Write the counter and log in one step, so a failed write leaves the old file whole."""
    data: dict[str, object] = {"next_serial": ledger.next_serial}
    if ledger.runs:
        data["runs"] = [run_table(run) for run in ledger.runs]
    try:
        with replacing(counter) as unfinished:
            unfinished.write_text(LEDGER_HEADER + tomli_w.dumps(data), encoding="utf-8")
    except OSError as error:
        raise PassDataError(f"Could not write {counter}: {error}") from error


@contextmanager
def ledger_lock(counter: Path) -> Iterator[None]:
    """Hold the counter's lock, so one run at a time rereads and replaces it.

    The lock is on a file beside the counter, since replacing the counter would leave a
    lock on the counter itself behind on the old file.
    """
    try:
        lock = counter.with_name(f"{counter.name}.lock").open("a")
    except OSError as error:
        raise PassDataError(f"Could not lock {counter}: {error}") from error
    with lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def reserve_serials(counter: Path, run: PassRun, read_at_start: Ledger) -> None:
    """Log a run and move the counter past its serials, which a reprint may already be behind.

    Refuses if the file has changed since this run read it, since another run may then
    have printed the same serials. The lock keeps another run from changing it between
    that check and the write, which would lose one run's log entry.
    """
    with ledger_lock(counter):
        current = read_ledger(counter)
        if current != read_at_start:
            raise PassDataError(
                f"{counter} changed during this run, so another run may have used the same "
                "serials. Nothing was written; run again"
            )
        write_ledger(
            counter,
            Ledger(max(current.next_serial, run.serials.stop), (*current.runs, run)),
        )
