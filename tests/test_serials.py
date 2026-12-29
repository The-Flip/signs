from datetime import UTC, date, datetime

import pytest

from signs.problems import PassDataError
from signs.serials import (
    LAST_SERIAL,
    Ledger,
    PassRun,
    allocate_serials,
    format_serial,
    logged,
)

PRINTED_AT = datetime(2027, 1, 15, 14, 30, tzinfo=UTC)


def run_of(serials: range, expires: date = date(2028, 1, 31)) -> PassRun:
    return PassRun(serials, expires, "Front desk", PRINTED_AT)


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


def test_logging_a_run_moves_the_counter_past_it() -> None:
    run = run_of(range(101, 117))

    assert logged(Ledger(101), run, Ledger(101)) == Ledger(117, (run,))


def test_reprint_is_logged_without_moving_the_counter_back() -> None:
    run = run_of(range(101, 109))

    assert logged(Ledger(501), run, Ledger(501)) == Ledger(501, (run,))


@pytest.mark.parametrize(
    "meanwhile",
    [Ledger(117), Ledger(101, (run_of(range(1, 9)),))],
    ids=["counter moved", "run logged"],
)
def test_counter_changed_by_another_run_is_refused(meanwhile: Ledger) -> None:
    with pytest.raises(PassDataError, match="changed during this run"):
        logged(meanwhile, run_of(range(101, 109)), Ledger(101))
