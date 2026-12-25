"""Choosing a machine, and editing, previewing and restoring its sign."""

import logging
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.contrib import messages
from django.forms.models import model_to_dict
from django.http import Http404, HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from signs.flipfix import Machine
from signs.machine_signs import preview_sign
from signs.problems import MachineDataError, RenderError, SignTextError, TemplateCheckError
from signs.render import describe_problems
from signs.sign_text import parse_markdown
from signs.web.accounts.session import signed_in_user
from signs.web.assets.models import Asset
from signs.web.assets.storing import AssetError, copy_with_folder
from signs.web.machines.editing import EditConflictError, save_sign
from signs.web.machines.forms import SignForm
from signs.web.machines.listing import find_machine, machine_list, why_not_ready
from signs.web.machines.models import (
    FIELD_COLUMNS,
    FIELD_LABELS,
    SignContent,
    SignRevision,
    changed_fields,
    sign_columns,
)

logger = logging.getLogger(__name__)

# Short enough that int() always takes it; no sign has a billion versions.
VERSION_NUMBER = re.compile(r"[0-9]{1,9}")
# What a PDF's suggested file name may hold, so an odd asset id can't break the header.
SAFE_FILENAME = re.compile(r"[A-Za-z0-9_-]+")


@require_GET
def machines(request: HttpRequest) -> HttpResponse:
    return render(request, "machines/list.html", {"machines": machine_list()})


@require_http_methods(["GET", "POST"])
def edit(request: HttpRequest, asset_id: str) -> HttpResponseBase:
    """Edit a machine's sign. A machine without one can be given one if FlipFix knows it."""
    sign = SignContent.objects.filter(asset_id=asset_id).first()
    try:
        machine, flipfix_error = find_machine(asset_id), None
    except MachineDataError as error:
        machine, flipfix_error = None, str(error)
    if sign is None and machine is None:
        if flipfix_error:
            # Only FlipFix can say whether there's a machine to start a sign for.
            return render(
                request,
                "machines/flipfix_unavailable.html",
                {"asset_id": asset_id, "flipfix_error": flipfix_error},
                status=503,
            )
        raise Http404("FlipFix has no machine with that asset id")
    conflict = None
    restoring = None
    if request.method == "POST":
        form = SignForm(request.POST)
        if form.is_valid():
            try:
                revision = save_sign(
                    asset_id,
                    form.sign_values(),
                    form.cleaned_data["version"],
                    saved_by=signed_in_user(request),
                    note=form.cleaned_data["note"],
                )
            except EditConflictError as error:
                conflict = conflict_details(error.current, form.cleaned_data["version"])
                # Saving again now overwrites the other edit, knowing what it was.
                data = request.POST.copy()
                data["version"] = str(error.current.version)
                form = SignForm(data)
            else:
                if revision is None:
                    messages.info(request, "Nothing had changed, so nothing was saved.")
                else:
                    messages.success(request, f"Saved version {revision.number}.")
                return redirect("machine-edit", asset_id=asset_id)
    else:
        form, restoring = unbound_form(request, sign, machine)
    context: dict[str, object] = {
        "asset_id": asset_id,
        "heading": (sign.title if sign else "") or (machine.name if machine else "") or asset_id,
        "sign": sign,
        "machine": machine,
        "flipfix_error": flipfix_error,
        "form": form,
        "not_ready": why_not_ready(sign),
        "conflict": conflict,
        "restoring": restoring,
        "preview": preview_context(str(form["main_text"].value() or "")),
        "can_preview_pdf": machine_template_asset() is not None,
    }
    return render(request, "machines/edit.html", context)


def unbound_form(
    request: HttpRequest, sign: SignContent | None, machine: Machine | None
) -> tuple[SignForm, SignRevision | None]:
    """The form as the sign is now, or as an earlier version of it to be restored."""
    version = sign.version if sign else 0
    number = request.GET.get("revision")
    if sign is not None and number is not None:
        if not VERSION_NUMBER.fullmatch(number):
            raise Http404("Versions are numbered")
        restoring = get_object_or_404(sign.revisions, number=int(number))
        initial = {**restoring.field_values(), "version": version}
        return SignForm(initial=initial), restoring
    if sign is not None:
        return SignForm(initial={**model_to_dict(sign), "version": version}), None
    title = machine.name if machine else ""
    return SignForm(initial={"title": title, "version": 0}), None


def conflict_details(current: SignContent, base_version: int) -> list[tuple[str, str]]:
    """What changed between the version the editor started from and the sign now."""
    base = current.revisions.filter(number=base_version).first()
    now = current.field_values()
    changed = changed_fields(base.field_values() if base else {}, now)
    return [(FIELD_LABELS[field], now[field]) for field in changed]


@require_POST
def preview(request: HttpRequest, asset_id: str) -> HttpResponse:
    """The main text as it would read on the sign, for the editor's live preview."""
    context = {"preview": preview_context(request.POST.get("main_text", ""))}
    return render(request, "machines/_preview.html", context)


def preview_context(text: str) -> dict[str, object]:
    try:
        return {"paragraphs": parse_markdown(text) if text.strip() else []}
    except SignTextError as error:
        return {"error": str(error)}


@require_POST
def sign_pdf(request: HttpRequest, asset_id: str) -> HttpResponse:
    """The sign as the form has it, saved or not, rendered as it would print.

    Unlike editing, this doesn't ask FlipFix whether the machine exists: a preview
    saves nothing, so there's nothing to protect.
    """
    template_asset = machine_template_asset()
    if template_asset is None:
        return render(request, "machines/pdf_unavailable.html", status=503)
    form = SignForm(request.POST)
    if not form.is_valid():
        return pdf_failed(request, asset_id, form_problems(form))
    try:
        with TemporaryDirectory(prefix="signs-template-") as work:
            template = copy_with_folder(template_asset.path, Path(work))
            pdf = preview_sign(sign_columns(asset_id, form.sign_values()), template)
    except TemplateCheckError as error:
        return pdf_failed(request, asset_id, describe_problems(error.problems))
    except RenderError, AssetError:
        # Nothing the editor can fix, such as Scribus failing or a file missing from storage.
        logger.exception("Could not preview the sign for %s", asset_id)
        context = {"asset_id": asset_id}
        return render(request, "machines/pdf_error.html", context, status=500)
    return pdf_response(pdf, asset_id)


def machine_template_asset() -> Asset | None:
    """The uploaded Scribus template PDF previews fill, or None if there's none."""
    configured = settings.SIGNS_MACHINE_TEMPLATE_ASSET
    return Asset.objects.filter(path=configured).first() if configured else None


def form_problems(form: SignForm) -> list[str]:
    """Each of the form's errors, labelled with its field where it has one."""
    problems = [f"{field.label}: {error}" for field in form for error in field.errors]
    return [*problems, *form.non_field_errors()]


def pdf_failed(request: HttpRequest, asset_id: str, problems: list[str]) -> HttpResponse:
    """Why the sign wouldn't print as it is, for the editor to fix."""
    context = {"asset_id": asset_id, "problems": problems}
    return render(request, "machines/pdf_failed.html", context, status=422)


def pdf_response(pdf: bytes, asset_id: str) -> HttpResponse:
    """The PDF, to show in the browser tab and never keep, since it may not be saved."""
    filename = asset_id if SAFE_FILENAME.fullmatch(asset_id) else "sign"
    return HttpResponse(
        pdf,
        content_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{filename}.pdf"',
            "Cache-Control": "no-store",
        },
    )


@require_GET
def history(request: HttpRequest, asset_id: str) -> HttpResponse:
    sign = get_object_or_404(SignContent, asset_id=asset_id)
    revisions = list(sign.revisions.select_related("saved_by"))
    earlier = [*revisions[1:], None]
    changes = [
        (revision, labels_changed(before, revision))
        for revision, before in zip(revisions, earlier, strict=True)
    ]
    return render(request, "machines/history.html", {"sign": sign, "changes": changes})


def labels_changed(before: SignRevision | None, after: SignRevision) -> list[str]:
    """The labels of the fields a revision changed. The first revision changed every filled one."""
    previous = before.field_values() if before else {}
    return [FIELD_LABELS[field] for field in changed_fields(previous, after.field_values())]


@require_GET
def revision(request: HttpRequest, asset_id: str, number: int) -> HttpResponse:
    sign = get_object_or_404(SignContent, asset_id=asset_id)
    shown = get_object_or_404(sign.revisions.select_related("saved_by"), number=number)
    values = shown.field_values()
    fields = [(FIELD_LABELS[field], values[field]) for field in FIELD_COLUMNS]
    context = {
        "sign": sign,
        "revision": shown,
        "fields": fields,
        "is_current": number == sign.version,
    }
    return render(request, "machines/revision.html", context)
