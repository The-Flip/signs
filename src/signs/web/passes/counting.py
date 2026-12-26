"""The serial counter in the database, as the library's `SerialCounter`."""

from django.db import IntegrityError, transaction

from signs.problems import PassDataError
from signs.serials import Ledger, PassRun, logged
from signs.web.accounts.models import User
from signs.web.passes.models import LoggedRun, PassCounter

NO_COUNTER = (
    "There's no serial counter yet. If passes have been printed, import their counter, "
    "since starting again would reissue their serials"
)


def the_counter() -> PassCounter | None:
    return PassCounter.objects.filter(id=PassCounter.ONLY).first()


def read_ledger() -> Ledger:
    """The next serial and every logged run, refusing to start without a counter.

    A counter at or behind a logged serial, say after an edit by hand, is refused too,
    since it would hand that serial out again.
    """
    counter = the_counter()
    if counter is None:
        raise PassDataError(NO_COUNTER)
    runs = tuple(run.as_run() for run in LoggedRun.objects.all())
    last_logged = max((run.serials[-1] for run in runs), default=-1)
    if counter.next_serial <= last_logged:
        raise PassDataError(
            f"The next serial is {counter.next_serial}, but serials up to {last_logged} are "
            "logged, so nothing prints until the counter is set after the last one printed"
        )
    return Ledger(counter.next_serial, runs)


class DatabaseCounter:
    """Serials for one person's run, logged as theirs."""

    def __init__(self, printed_by: User) -> None:
        self.printed_by = printed_by
        self.logged_run: LoggedRun | None = None

    def read(self) -> Ledger:
        return read_ledger()

    def reserve(self, run: PassRun, read_at_start: Ledger) -> None:
        """Log the run and advance the counter in one transaction.

        The counter's row stays locked until it commits, so another run can't read the
        ledger between this check and the write.
        """
        with transaction.atomic():
            counter = PassCounter.objects.select_for_update().filter(id=PassCounter.ONLY).first()
            if counter is None:
                raise PassDataError(NO_COUNTER)
            after = logged(read_ledger(), run, read_at_start)
            counter.next_serial = after.next_serial
            counter.save(update_fields=["next_serial"])
            logged_run = LoggedRun.of(run, self.printed_by)
            logged_run.save()
        # Only once it's committed, so a failed commit doesn't look like used serials.
        self.logged_run = logged_run


def import_ledger(ledger: Ledger) -> None:
    """Start the counter from the CLI's, keeping its log. Refused once there's a counter."""
    already = PassDataError("There's already a serial counter, so nothing was imported")
    try:
        with transaction.atomic():
            if PassCounter.objects.exists():
                raise already
            PassCounter.objects.create(next_serial=ledger.next_serial)
            LoggedRun.objects.bulk_create(LoggedRun.of(run, None) for run in ledger.runs)
    except IntegrityError as error:
        # The counter's fixed id refuses a second import racing this one.
        raise already from error
