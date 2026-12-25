"""The file list, and uploading, downloading and deleting files."""

import logging
from itertools import groupby

from django.contrib import messages
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from signs.web.accounts.session import signed_in_user
from signs.web.assets.forms import UploadForm
from signs.web.assets.models import Asset
from signs.web.assets.storing import STORAGE_ERRORS, AssetError, delete_asset, save_assets

logger = logging.getLogger(__name__)


@require_GET
def assets(request: HttpRequest) -> HttpResponse:
    return file_list(request, UploadForm())


def file_list(request: HttpRequest, form: UploadForm, status: int = 200) -> HttpResponse:
    files = sorted(Asset.objects.select_related("uploaded_by"), key=lambda a: (a.folder, a.name))
    folders = [(folder, list(inside)) for folder, inside in groupby(files, lambda a: a.folder)]
    return render(request, "assets/list.html", {"folders": folders, "form": form}, status=status)


@require_POST
def upload(request: HttpRequest) -> HttpResponse:
    form = UploadForm(request.POST, request.FILES)
    if not form.is_valid():
        return file_list(request, form, status=400)
    uploads = form.uploads()
    try:
        save_assets(uploads, uploaded_by=signed_in_user(request))
    except AssetError as error:
        form.add_error("file", str(error))
        return file_list(request, form, status=400)
    except STORAGE_ERRORS:
        logger.exception("Couldn't save uploads to storage")
        form.add_error("file", "Storage isn't answering, so nothing was uploaded. Try again soon.")
        return file_list(request, form, status=503)
    messages.success(request, f"Uploaded {', '.join(path for path, _ in uploads)}.")
    return redirect("assets")


@require_GET
def download(request: HttpRequest, path: str) -> HttpResponseBase:
    asset = get_object_or_404(Asset, path=path)
    try:
        content = default_storage.open(asset.stored_name, "rb")
    except FileNotFoundError as error:
        # The record stays, so the file can be uploaded again or deleted.
        raise Http404(f"{path} is missing from storage") from error
    except STORAGE_ERRORS:
        return storage_unavailable(path)
    try:
        # The bucket fetches the bytes only now, as the response sizes them.
        return FileResponse(content, as_attachment=True, filename=asset.name)
    except STORAGE_ERRORS:
        content.close()
        return storage_unavailable(path)


def storage_unavailable(path: str) -> HttpResponse:
    logger.exception("Couldn't read %s from storage", path)
    return HttpResponse("Storage isn't answering. Try again soon.", status=503)


@require_POST
def delete(request: HttpRequest) -> HttpResponse:
    path = request.POST.get("path", "")
    try:
        delete_asset(path)
    except Asset.DoesNotExist as missing:
        raise Http404("No file at that path") from missing
    messages.success(request, f"Deleted {path}.")
    return redirect("assets")
