"""The pass serial counter and the log of every run, which only ever grow."""

from typing import ClassVar

from django.conf import settings
from django.db import models

from signs.serials import LAST_SERIAL, PassRun, format_serial
from signs.web.accounts.models import User


class PassCounter(models.Model):
    """The serial after the last one handed out. There is only ever one row.

    It exists once the CLI's counter is imported, or a first one is made; until then,
    nothing prints, since starting again from 1 would reissue serials.
    """

    ONLY = 1

    id = models.PositiveSmallIntegerField(primary_key=True, default=ONLY)
    next_serial = models.PositiveIntegerField()

    class Meta:
        constraints: ClassVar = [
            models.CheckConstraint(condition=models.Q(id=1), name="one_serial_counter"),
        ]

    def __str__(self) -> str:
        return f"Next serial {format_serial(self.next_serial)}"


class LoggedRun(models.Model):
    """One run of passes, as printed, with its PDF if storage kept it."""

    first = models.PositiveIntegerField()
    last = models.PositiveIntegerField()
    expires = models.DateField()
    # Unbounded, as the CLI's counter was; the form limits new entries.
    recipient = models.TextField("for")
    message = models.TextField(blank=True)
    reprint = models.BooleanField(default=False)
    printed_at = models.DateTimeField()
    printed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="Blank for runs imported from the CLI's counter",
    )
    pdf = models.FileField(max_length=100, blank=True)

    class Meta:
        # The order they were logged in, which reprints' expiry dates depend on. That's
        # not printed_at's order: a run's time is taken before it waits for the lock.
        ordering: ClassVar = ["id"]
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=models.Q(first__lte=models.F("last"), last__lte=LAST_SERIAL),
                name="serials_in_order",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.first_serial} to {self.last_serial} for {self.recipient}"

    @property
    def first_serial(self) -> str:
        return format_serial(self.first)

    @property
    def last_serial(self) -> str:
        return format_serial(self.last)

    @property
    def passes(self) -> int:
        return self.last - self.first + 1

    def as_run(self) -> PassRun:
        """The run as the library logs it."""
        return PassRun(
            serials=range(self.first, self.last + 1),
            expires=self.expires,
            recipient=self.recipient,
            printed_at=self.printed_at,
            message=self.message or None,
            reprint=self.reprint,
        )

    @classmethod
    def of(cls, run: PassRun, printed_by: User | None) -> LoggedRun:
        """An unsaved row for a run the library made."""
        return cls(
            first=run.serials[0],
            last=run.serials[-1],
            expires=run.expires,
            recipient=run.recipient,
            message=run.message or "",
            reprint=run.reprint,
            printed_at=run.printed_at,
            printed_by=printed_by,
        )
