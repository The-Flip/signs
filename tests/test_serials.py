import os
import threading
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from signs.problems import PassDataError
from signs.serials import (
    LAST_SERIAL,
    Ledger,
    PassRun,
    allocate_serials,
    format_serial,
    ledger_lock,
    read_ledger,
    reserve_serials,
    write_ledger,
)

PRINTED_AT = datetime(2027, 1, 15, 14, 30, tzinfo=UTC)


def run_of(serials: range, expires: date = date(2028, 1, 31)) -> PassRun:
    return PassRun(serials, expires, "Front desk", PRINTED_AT)


def write_counter(directory: Path, next_serial: int) -> Path:
    counter = directory / "passes.toml"
    counter.write_text(f"next_serial = {next_serial}\n")
    return counter


def test_serials_are_zero_padded_to_six_digits() -> None:
    assert [format_serial(serial) for serial in (0, 42, LAST_SERIAL)] == [
        "000000",
        "000042",
        "999999",
    ]


def test_serials_run_up_to_the_last_six_digit_number() -> None:
    assert allocate_serials(LAST_SERIAL - 7, 8)[-1] == LAST_SERIAL


@pytest.mark.parametrize("first", [LAST_SERIAL - 6, -1], ids=["too long", "negative"])
def test_serials_that_cant_be_printed_are_refused(first: int) -> None:
    with pytest.raises(PassDataError, match="don't fit in 6 digits"):
        allocate_serials(first, 8)


@pytest.mark.parametrize(
    "content",
    ["next_serial = -1\n", "next_serial = true\n", "next_serial = '7'\n", "# Nothing yet\n"],
    ids=["negative", "bool", "string", "absent"],
)
def test_counter_without_a_usable_serial_is_refused(tmp_path: Path, content: str) -> None:
    counter = tmp_path / "passes.toml"
    counter.write_text(content)

    with pytest.raises(PassDataError, match="needs next_serial set to a whole number"):
        read_ledger(counter)


def test_unreadable_counter_is_refused(tmp_path: Path) -> None:
    counter = tmp_path / "passes.toml"
    counter.write_text("next_serial =")

    with pytest.raises(PassDataError, match="Can't read serial counter"):
        read_ledger(counter)


def test_missing_counter_warns_against_starting_over(tmp_path: Path) -> None:
    with pytest.raises(PassDataError) as error:
        read_ledger(tmp_path / "passes.toml")

    assert "starting again would reissue their serials" in str(error.value)
    assert "Before the first pass is printed, create it containing `next_serial = 1`" in str(
        error.value
    )


def test_counter_without_a_log_has_no_runs(tmp_path: Path) -> None:
    assert read_ledger(write_counter(tmp_path, 33)) == Ledger(33)


def test_log_reads_back_as_written(tmp_path: Path) -> None:
    counter = tmp_path / "passes.toml"
    noted = PassRun(range(1, 9), date(2028, 1, 31), "Sponsor", PRINTED_AT, 'Raffle "prizes"\nx')
    ledger = Ledger(
        17, (noted, PassRun(range(1, 9), date(2028, 1, 31), "me", PRINTED_AT, None, True))
    )

    write_ledger(counter, ledger)

    assert read_ledger(counter) == ledger
    assert counter.read_text().startswith("#")


@pytest.mark.parametrize(
    ("run", "message"),
    [
        ("first = 1", "needs last as a whole number"),
        (
            'first = 1\nlast = 8\nexpires = 2028-01-31T00:00:00\nfor = "x"\nprinted_at = 2027-01-15T14:30:00Z',
            "needs expires as a date, such as",
        ),
        (
            'first = true\nlast = 8\nexpires = 2028-01-31\nfor = "x"\nprinted_at = 2027-01-15T14:30:00Z',
            "needs first as a whole number",
        ),
        (
            'first = 1\nlast = 8\nexpires = 2028-01-31\nfor = "x"\nprinted_at = 2027-01-15T14:30:00Z\nmessage = 3',
            "needs message as text",
        ),
        (
            'first = 9\nlast = 8\nexpires = 2028-01-31\nfor = "x"\nprinted_at = 2027-01-15T14:30:00Z',
            "ends before it starts",
        ),
    ],
    ids=["missing", "datetime for date", "bool for int", "optional of wrong type", "backwards"],
)
def test_unusable_logged_run_is_refused(tmp_path: Path, run: str, message: str) -> None:
    counter = tmp_path / "passes.toml"
    counter.write_text(f"next_serial = 9\n[[runs]]\n{run}\n")

    with pytest.raises(PassDataError, match=f"Run 1 in .* {message}"):
        read_ledger(counter)


def test_counter_behind_its_logged_runs_is_refused(tmp_path: Path) -> None:
    counter = tmp_path / "passes.toml"
    write_ledger(counter, Ledger(81, (run_of(range(1, 81)),)))
    counter.write_text(counter.read_text().replace("next_serial = 81", "next_serial = 80"))

    with pytest.raises(PassDataError, match="next_serial is 80, but serials up to 80 are logged"):
        read_ledger(counter)


@pytest.mark.parametrize(
    ("content", "key"),
    [
        ("next_serial = 9\nnext = 10\n", "next"),
        (
            'next_serial = 9\n[[runs]]\nfirst = 1\nlast = 8\nexpires = 2028-01-31\nfor = "x"\n'
            "printed_at = 2027-01-15T14:30:00Z\nnote = 1\n",
            "note",
        ),
    ],
    ids=["top level", "in a run"],
)
def test_unknown_keys_are_refused_rather_than_lost(tmp_path: Path, content: str, key: str) -> None:
    counter = tmp_path / "passes.toml"
    counter.write_text(content)

    with pytest.raises(PassDataError, match=f"doesn't know {key}"):
        read_ledger(counter)


def test_log_that_isnt_a_list_of_runs_is_refused(tmp_path: Path) -> None:
    counter = tmp_path / "passes.toml"
    counter.write_text("next_serial = 9\nruns = 3\n")

    with pytest.raises(PassDataError, match="needs runs as a list"):
        read_ledger(counter)


@pytest.mark.parametrize(
    ("runs", "expires"),
    [
        ((run_of(range(1, 17)),), date(2028, 1, 31)),
        ((run_of(range(1, 5)), run_of(range(5, 9))), date(2028, 1, 31)),
        ((run_of(range(1, 5)), run_of(range(5, 9), date(2028, 2, 29))), None),
        ((run_of(range(1, 9)), run_of(range(1, 9), date(2028, 2, 29))), date(2028, 2, 29)),
        ((run_of(range(1, 5)),), None),
        ((), None),
    ],
    ids=["one run", "two runs, one date", "two dates", "reprinted", "partly logged", "unlogged"],
)
def test_logged_expiry_is_known_when_every_serials_latest_run_agrees(
    runs: tuple[PassRun, ...], expires: date | None
) -> None:
    assert Ledger(17, runs).expiry_of(range(1, 9)) == expires


def test_reserving_logs_the_run_and_moves_the_counter_past_it(tmp_path: Path) -> None:
    counter = write_counter(tmp_path, 101)
    run = run_of(range(101, 117))

    reserve_serials(counter, run, Ledger(101))

    assert read_ledger(counter) == Ledger(117, (run,))


def test_reprint_is_logged_without_moving_the_counter_back(tmp_path: Path) -> None:
    counter = write_counter(tmp_path, 501)
    run = run_of(range(101, 109))

    reserve_serials(counter, run, Ledger(501))

    assert read_ledger(counter) == Ledger(501, (run,))


@pytest.mark.parametrize(
    "meanwhile",
    [Ledger(117), Ledger(101, (run_of(range(1, 9)),))],
    ids=["counter moved", "run logged"],
)
def test_counter_changed_by_another_run_is_refused(tmp_path: Path, meanwhile: Ledger) -> None:
    counter = tmp_path / "passes.toml"
    write_ledger(counter, meanwhile)

    with pytest.raises(PassDataError, match="changed during this run"):
        reserve_serials(counter, run_of(range(101, 109)), Ledger(101))

    assert read_ledger(counter) == meanwhile


def test_reserving_waits_for_another_run_to_finish_with_the_file(tmp_path: Path) -> None:
    counter = write_counter(tmp_path, 101)
    other_run = run_of(range(101, 109))
    errors: list[Exception] = []

    def reserve() -> None:
        try:
            reserve_serials(counter, run_of(range(101, 109)), Ledger(101))
        except PassDataError as error:
            errors.append(error)

    with ledger_lock(counter):
        waiting = threading.Thread(target=reserve)
        waiting.start()
        waiting.join(timeout=0.3)
        assert waiting.is_alive()
        write_ledger(counter, Ledger(109, (other_run,)))
    waiting.join()

    assert [str(error) for error in errors] == [
        f"{counter} changed during this run, so another run may have used the same serials. "
        "Nothing was written; run again"
    ]
    assert read_ledger(counter) == Ledger(109, (other_run,))


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to read-only directories")
def test_unwritable_counter_folder_is_reported(tmp_path: Path) -> None:
    counter = write_counter(tmp_path, 101)
    tmp_path.chmod(0o555)
    try:
        with pytest.raises(PassDataError, match="Could not lock"):
            reserve_serials(counter, run_of(range(101, 109)), Ledger(101))
        with pytest.raises(PassDataError, match="Could not write"):
            write_ledger(counter, Ledger(109))
    finally:
        tmp_path.chmod(0o755)

    assert read_ledger(counter) == Ledger(101)
