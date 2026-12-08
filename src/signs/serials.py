"""Hand out pass serials from a counter file, so no serial is printed twice.

The counter holds the serial after the last one handed out. It only ever moves forward.
"""

import tomllib
from pathlib import Path

from signs.output import replacing
from signs.problems import PassDataError

SERIAL_DIGITS = 6
LAST_SERIAL = 10**SERIAL_DIGITS - 1
COUNTER_HEADER = "# The serial on the next pass printed. `signs passes` advances it.\n"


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


def read_next_serial(counter: Path) -> int:
    """Return the next serial to hand out, refusing a missing or unreadable counter.

    A missing counter isn't taken to mean 1, because that would reissue every serial.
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
    value = data.get("next_serial")
    # bool is a subclass of int, and `next_serial = true` isn't a serial
    if type(value) is not int or value < 0:
        raise PassDataError(f"{counter} needs next_serial set to a whole number, 0 or more")
    return value


def write_next_serial(counter: Path, value: int) -> None:
    try:
        with replacing(counter) as unfinished:
            unfinished.write_text(f"{COUNTER_HEADER}next_serial = {value}\n", encoding="utf-8")
    except OSError as error:
        raise PassDataError(f"Could not write {counter}: {error}") from error


def reserve_serials(counter: Path, serials: range, read_at_start: int) -> None:
    """Move the counter past `serials`, which a reprint may already be behind.

    Refuses if the counter has changed since this run read it, since another run may
    then have printed the same serials.
    """
    current = read_next_serial(counter)
    if current != read_at_start:
        raise PassDataError(
            f"{counter} changed from {read_at_start} to {current} during this run, "
            "so another run may have used the same serials. Nothing was written; run again"
        )
    write_next_serial(counter, max(current, serials.stop))
