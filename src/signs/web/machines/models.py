"""What each machine's sign says, and every version of it."""

from collections.abc import Mapping
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone

from signs.machines import SignContent as SignColumns

# Each field and the column it is in the sign content, which is what templates
# name: a template's %MainText% is the `main_text` field. The order is the form's.
FIELD_COLUMNS: dict[str, str] = {
    "title": "Title",
    "manufacturer": "Manufacturer",
    "address": "Address",
    "month": "Month",
    "year": "Year",
    "ipdb_id": "IPDBid",
    "produced": "Produced",
    "ownership": "Ownership",
    "illustration": "Illustration",
    "heading1": "Heading1",
    "info1": "Info1",
    "heading2": "Heading2",
    "info2": "Info2",
    "heading3": "Heading3",
    "info3": "Info3",
    "main_text": "MainText",
    "sources_notes": "Sources/Notes",
}
COLUMN_FIELDS = {column: field for field, column in FIELD_COLUMNS.items()}
ASSET_ID_COLUMN = "asset_id"


def sign_columns(asset_id: str, values: Mapping[str, str]) -> SignColumns:
    """Field values as templates and the CLI see them, keyed by column."""
    return {
        ASSET_ID_COLUMN: asset_id,
        **{column: values[field] for field, column in FIELD_COLUMNS.items()},
    }


def short_text(label: str, help_text: str = "") -> models.CharField[str, str]:
    return models.CharField(label, max_length=200, blank=True, help_text=help_text)


class SignContent(models.Model):
    """The sign for one physical machine, as it is now."""

    asset_id = models.CharField(max_length=20, unique=True, help_text="FlipFix's asset id")
    title = short_text("Title")
    manufacturer = short_text("Manufacturer")
    address = short_text("Address", "Where the manufacturer was")
    month = short_text("Month")
    year = short_text("Year")
    ipdb_id = short_text("IPDB id")
    produced = short_text("Produced", "How many were made. Leave blank to leave the line off.")
    ownership = short_text("Ownership")
    illustration = short_text("Illustration")
    heading1 = short_text("Heading 1")
    info1 = short_text("Info 1")
    heading2 = short_text("Heading 2")
    info2 = short_text("Info 2")
    heading3 = short_text("Heading 3")
    info3 = short_text("Info 3")
    main_text = models.TextField("Main text", blank=True)
    sources_notes = models.TextField("Sources and notes", blank=True)
    version = models.PositiveIntegerField(
        default=0, help_text="The number of the latest revision, so edits can't overwrite others"
    )

    class Meta:
        ordering: ClassVar[list[str]] = ["asset_id"]

    def __str__(self) -> str:
        return f"{self.asset_id} {self.title}".strip()

    def field_values(self) -> dict[str, str]:
        """The content keyed by model field."""
        return {field: getattr(self, field) for field in FIELD_COLUMNS}

    def columns(self) -> SignColumns:
        """The content as templates and the CLI see it, keyed by column."""
        return sign_columns(self.asset_id, self.field_values())


# Each sign field's name as people read it, such as "Main text".
FIELD_LABELS = {
    f.name: str(f.verbose_name) for f in SignContent._meta.fields if f.name in FIELD_COLUMNS
}


def changed_fields(before: Mapping[str, str], after: Mapping[str, str]) -> list[str]:
    """The sign fields that differ, in form order. A missing field counts as blank."""
    return [field for field in FIELD_COLUMNS if before.get(field, "") != after.get(field, "")]


class SignRevision(models.Model):
    """One saved version of a sign, kept whole, so any version can be seen or restored."""

    sign = models.ForeignKey(SignContent, on_delete=models.CASCADE, related_name="revisions")
    number = models.PositiveIntegerField()
    content = models.JSONField(help_text="Every column, as the sign said after this save")
    saved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        help_text="Blank for an import",
    )
    saved_at = models.DateTimeField(default=timezone.now)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-number"]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["sign", "number"], name="one_revision_per_number")
        ]

    def __str__(self) -> str:
        return f"{self.sign.asset_id} revision {self.number}"

    def field_values(self) -> dict[str, str]:
        """The revision's content keyed by model field, as a form takes it."""
        stored: dict[str, str] = self.content
        return {field: stored.get(column, "") for field, column in FIELD_COLUMNS.items()}
