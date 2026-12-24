from typing import Any, ClassVar

from django import forms

from signs.sign_text import sign_text_problems
from signs.web.machines.models import COLUMN_FIELDS, FIELD_COLUMNS, SignContent

LONG_TEXT = ("main_text", "sources_notes")


class SignForm(forms.ModelForm[SignContent]):
    """A sign's content. Content that couldn't be printed is refused."""

    version = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    note = forms.CharField(
        label="What did you change?",
        max_length=200,
        required=False,
        help_text="Optional. It's shown in the sign's history.",
    )

    class Meta:
        model = SignContent
        fields: ClassVar[list[str]] = list(FIELD_COLUMNS)
        widgets: ClassVar[dict[str, forms.Widget]] = {
            "main_text": forms.Textarea(attrs={"rows": 14}),
            "sources_notes": forms.Textarea(attrs={"rows": 4}),
        }

    def clean(self) -> dict[str, Any]:
        super().clean()
        cleaned = self.cleaned_data
        for field in LONG_TEXT:
            if isinstance(cleaned.get(field), str):
                # Browsers send a textarea's line breaks as \r\n.
                cleaned[field] = cleaned[field].replace("\r\n", "\n").replace("\r", "\n")
        columns = {FIELD_COLUMNS[f]: v for f, v in cleaned.items() if f in FIELD_COLUMNS}
        for problem in sign_text_problems(columns):
            self.add_error(COLUMN_FIELDS[problem.column], problem.message)
        return cleaned

    def sign_values(self) -> dict[str, str]:
        return {field: self.cleaned_data[field] for field in FIELD_COLUMNS}
