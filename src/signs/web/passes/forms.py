from datetime import date
from typing import Any

from django import forms

from signs.passes import AVERY_16431, PassOrder
from signs.serials import LAST_SERIAL

# Each sheet is two Inkscape runs, and a run must finish well inside a web worker's
# timeout. Print more passes as more runs.
MAX_SHEETS = 10


class DateInput(forms.DateInput):
    input_type = "date"


class PassForm(forms.Form):
    """A new run of passes, or with `first`, a reprint of serials already printed."""

    sheets = forms.IntegerField(
        min_value=1,
        max_value=MAX_SHEETS,
        initial=1,
        help_text=f"{AVERY_16431.per_sheet} passes to a sheet of {AVERY_16431.name}.",
    )
    recipient = forms.CharField(label="For", max_length=200)
    message = forms.CharField(
        required=False, widget=forms.Textarea(attrs={"rows": 2}), help_text="A note for the log."
    )
    expires = forms.DateField(
        required=False,
        widget=DateInput,
        help_text="Leave it blank for the end of this month next year, or for a reprint, "
        "the date its passes were printed with.",
    )
    first = forms.IntegerField(
        label="First serial", required=False, min_value=0, max_value=LAST_SERIAL
    )
    # Kept apart from `first`, so a reprint with it cleared can't become a new run.
    reprint = forms.BooleanField(required=False, widget=forms.HiddenInput)

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if cleaned.get("reprint") and cleaned.get("first") is None and "first" not in self.errors:
            self.add_error("first", "Say which serial the reprint starts from.")
        if not cleaned.get("reprint"):
            # Only a reprint names its serials; a new run takes the next.
            cleaned["first"] = None
        return cleaned

    def order(self) -> PassOrder:
        """What to print, once the form is valid."""
        data = self.cleaned_data
        expires: date | None = data["expires"]
        return PassOrder(
            data["sheets"],
            recipient=data["recipient"].strip(),
            message=data["message"].strip() or None,
            first=data["first"],
            expires=expires,
        )
