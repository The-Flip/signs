"""Files Signs uses but the public repo can't hold, such as templates and their images."""

import re
from pathlib import PurePosixPath
from typing import ClassVar

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

MAX_PATH = 255
# Folders and names that start with a letter or digit, so nothing is hidden, and
# no `.` or `..` can lead out of the folder a template is copied into.
SEGMENT = r"[A-Za-z0-9][A-Za-z0-9._ -]*"
ASSET_PATH = re.compile(rf"{SEGMENT}(/{SEGMENT})*")


def path_problem(path: str) -> str | None:
    """Why a file can't be kept at this path, or None if it can."""
    if len(path) > MAX_PATH:
        return f"Paths can be at most {MAX_PATH} characters"
    if not ASSET_PATH.fullmatch(path):
        return (
            "Name files and folders with letters, digits, spaces, dots, dashes and "
            "underscores, starting with a letter or digit, and with / between folders"
        )
    return None


def validate_path(path: str) -> None:
    problem = path_problem(path)
    if problem:
        raise ValidationError(problem)


def folder_of(path: str) -> str:
    """The folder a path is in, or "" at the top."""
    parent = str(PurePosixPath(path).parent)
    return "" if parent == "." else parent


class Asset(models.Model):
    """One file, at the path pages and settings name it by.

    The bytes live in Django's default storage, under a name of their own.
    """

    path = models.CharField(max_length=MAX_PATH, unique=True, validators=[validate_path])
    file = models.FileField(max_length=100)
    size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True
    )
    uploaded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering: ClassVar[list[str]] = ["path"]

    def __str__(self) -> str:
        return self.path

    @property
    def folder(self) -> str:
        return folder_of(self.path)

    @property
    def name(self) -> str:
        return PurePosixPath(self.path).name

    @property
    def stored_name(self) -> str:
        """Where the bytes are in storage."""
        if not self.file.name:
            raise ValueError(f"{self.path} has no stored file")
        return self.file.name
