from typing import Any

from django import forms
from django.core.files.uploadedfile import UploadedFile

from signs.web.assets.models import path_problem
from signs.web.assets.storing import AssetError, check_upload


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    """Any number of files from one input, as Django's docs show."""

    widget = MultipleFileInput

    def clean(self, data: Any, initial: Any = None) -> list[UploadedFile[bytes]]:
        files = data if isinstance(data, list | tuple) else [data]
        if not files and self.required:
            # The base clean, which checks required, only runs for each file.
            raise forms.ValidationError(self.error_messages["required"], code="required")
        return [super().clean(file, initial) for file in files]


class UploadForm(forms.Form):
    folder = forms.CharField(
        required=False,
        help_text="Such as machine-signs. Leave it blank for the top.",
    )
    file = MultipleFileField(label="Files")

    def clean_folder(self) -> str:
        folder: str = self.cleaned_data["folder"].strip().strip("/")
        problem = path_problem(folder) if folder else None
        if problem:
            raise forms.ValidationError(problem)
        return folder

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        for path, file in self.uploads():
            try:
                check_upload(path, file.size or 0)
            except AssetError as error:
                self.add_error("file", str(error))
        return cleaned

    def uploads(self) -> list[tuple[str, UploadedFile[bytes]]]:
        """Each file with the path it will be kept at, once the form is valid."""
        folder = self.cleaned_data.get("folder")
        if folder is None:
            return []
        files: list[UploadedFile[bytes]] = self.cleaned_data.get("file", [])
        return [(f"{folder}/{file.name}" if folder else str(file.name), file) for file in files]
