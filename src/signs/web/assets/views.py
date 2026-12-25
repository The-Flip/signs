"""The file list, and uploading, downloading and deleting files."""

from itertools import groupby

from django.contrib import messages
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from signs.web.accounts.session import signed_in_user
from signs.web.assets.forms import UploadForm
from signs.web.assets.models import Asset
from signs.web.assets.storing import delete_asset, save_asset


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
    uploader = signed_in_user(request)
    uploads = form.uploads()
    for path, file in uploads:
        save_asset(path, file, uploaded_by=uploader)
    messages.success(request, f"Uploaded {', '.join(path for path, _ in uploads)}.")
    return redirect("assets")


@require_GET
def download(request: HttpRequest, path: str) -> HttpResponseBase:
    asset = get_object_or_404(Asset, path=path)
    return FileResponse(asset.file.open("rb"), as_attachment=True, filename=asset.name)


@require_POST
def delete(request: HttpRequest) -> HttpResponse:
    path = request.POST.get("path", "")
    if not Asset.objects.filter(path=path).exists():
        raise Http404("No file at that path")
    delete_asset(path)
    messages.success(request, f"Deleted {path}.")
    return redirect("assets")
