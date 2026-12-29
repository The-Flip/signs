"""Hand out pass serials, and log every run, so no serial is printed twice.

A counter holds the serial after the last one handed out, which only ever moves
forward, and a record of each run. The web app keeps it in its database; this module
says what any counter must do.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from signs.problems import PassDataError

SERIAL_DIGITS = 6
LAST_SERIAL = 10**SERIAL_DIGITS - 1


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
