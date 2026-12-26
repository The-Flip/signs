"""A serial counter kept in memory, standing in for the database's."""

from signs.serials import Ledger, PassRun, logged


class MemoryCounter:
    """Holds a ledger, and reserves as any counter must: refusing if it changed."""

    def __init__(self, next_serial: int, runs: tuple[PassRun, ...] = ()) -> None:
        self.ledger = Ledger(next_serial, runs)

    def read(self) -> Ledger:
        return self.ledger

    def reserve(self, run: PassRun, read_at_start: Ledger) -> None:
        self.ledger = logged(self.ledger, run, read_at_start)
