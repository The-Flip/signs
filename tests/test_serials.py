import os
from pathlib import Path

import pytest

from signs.problems import PassDataError
from signs.serials import (
    LAST_SERIAL,
    allocate_serials,
    format_serial,
    read_next_serial,
    reserve_serials,
)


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
    ["next_serial = -1\n", "next_serial = true\n", "next_serial = '7'\n", "other = 1\n"],
    ids=["negative", "bool", "string", "absent"],
)
def test_counter_without_a_usable_serial_is_refused(tmp_path: Path, content: str) -> None:
    counter = tmp_path / "passes.toml"
    counter.write_text(content)

    with pytest.raises(PassDataError, match="needs next_serial set to a whole number"):
        read_next_serial(counter)


def test_unreadable_counter_is_refused(tmp_path: Path) -> None:
    counter = tmp_path / "passes.toml"
    counter.write_text("next_serial =")

    with pytest.raises(PassDataError, match="Can't read serial counter"):
        read_next_serial(counter)


def test_missing_counter_warns_against_starting_over(tmp_path: Path) -> None:
    with pytest.raises(PassDataError) as error:
        read_next_serial(tmp_path / "passes.toml")

    assert "starting again would reissue their serials" in str(error.value)
    assert "Before the first pass is printed, create it containing `next_serial = 1`" in str(
        error.value
    )


def test_reserving_moves_the_counter_past_the_serials(tmp_path: Path) -> None:
    counter = write_counter(tmp_path, 101)

    reserve_serials(counter, range(101, 117), 101)

    assert read_next_serial(counter) == 117
    assert counter.read_text().startswith("#")


def test_reprint_never_moves_the_counter_back(tmp_path: Path) -> None:
    counter = write_counter(tmp_path, 501)

    reserve_serials(counter, range(101, 109), 501)

    assert read_next_serial(counter) == 501


def test_counter_changed_by_another_run_is_refused(tmp_path: Path) -> None:
    counter = write_counter(tmp_path, 117)

    with pytest.raises(PassDataError, match="changed from 101 to 117"):
        reserve_serials(counter, range(101, 109), 101)

    assert read_next_serial(counter) == 117


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to read-only directories")
def test_unwritable_counter_is_reported(tmp_path: Path) -> None:
    counter = write_counter(tmp_path, 101)
    tmp_path.chmod(0o555)
    try:
        with pytest.raises(PassDataError, match="Could not write"):
            reserve_serials(counter, range(101, 109), 101)
    finally:
        tmp_path.chmod(0o755)
