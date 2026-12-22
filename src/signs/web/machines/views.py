"""Choosing a machine, and editing, previewing and restoring its sign."""

from django.contrib import messages
from django.forms.models import model_to_dict
from django.http import Http404, HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from signs.flipfix import Machine
from signs.problems import SignTextError
from signs.sign_text import parse_markdown
from signs.web.accounts.session import signed_in_user
from signs.web.machines.editing import EditConflictError, save_sign
from signs.web.machines.forms import SignForm
from signs.web.machines.listing import find_machine, machine_list, why_not_ready
from signs.web.machines.models import FIELD_COLUMNS, SignContent, SignRevision, field_label


@require_GET
def machines(request: HttpRequest) -> HttpResponse:
    return render(request, "machines/list.html", {"machines": machine_list()})


@require_http_methods(["GET", "POST"])
def edit(request: HttpRequest, asset_id: str) -> HttpResponseBase:
    """Edit a machine's sign. A machine without one can be given one if FlipFix knows it."""
    sign = SignContent.objects.filter(asset_id=asset_id).first()
    machine = find_machine(asset_id)
    if sign is None and machine is None:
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
                    signed_in_user(request),
                    form.cleaned_data["note"],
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
    context = {
        "asset_id": asset_id,
        "sign": sign,
        "machine": machine,
        "form": form,
        "not_ready": why_not_ready(sign),
        "conflict": conflict,
        "restoring": restoring,
        "preview": preview_context(str(form["main_text"].value() or "")),
    }
    return render(request, "machines/edit.html", context)


def unbound_form(
    request: HttpRequest, sign: SignContent | None, machine: Machine | None
) -> tuple[SignForm, SignRevision | None]:
    """The form as the sign is now, or as an earlier version of it to be restored."""
    version = sign.version if sign else 0
    number = request.GET.get("revision")
    if sign is not None and number is not None:
        revision = get_object_or_404(sign.revisions, number=number)
        initial = {**revision.field_values(), "version": version}
        return SignForm(initial=initial), revision
    if sign is not None:
        return SignForm(initial={**model_to_dict(sign), "version": version}), None
    title = machine.name if machine else ""
    return SignForm(initial={"title": title, "version": 0}), None


def conflict_details(current: SignContent, base_version: int) -> list[tuple[str, str]]:
    """What changed between the version the editor started from and the sign now."""
    base = current.revisions.filter(number=base_version).first()
    before = base.field_values() if base else {}
    now = current.columns()
    return [
        (field_label(field), now[column])
        for field, column in FIELD_COLUMNS.items()
        if before.get(field, "") != now[column]
    ]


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


@require_GET
def history(request: HttpRequest, asset_id: str) -> HttpResponse:
    sign = get_object_or_404(SignContent, asset_id=asset_id)
    revisions = list(sign.revisions.select_related("saved_by"))
    changes = [
        (revision, changed_labels(revision, earlier))
        for revision, earlier in zip(revisions, [*revisions[1:], None], strict=True)
    ]
    return render(request, "machines/history.html", {"sign": sign, "changes": changes})


def changed_labels(revision: SignRevision, earlier: SignRevision | None) -> list[str]:
    before = earlier.field_values() if earlier else {}
    after = revision.field_values()
    return [field_label(field) for field in FIELD_COLUMNS if before.get(field, "") != after[field]]


@require_GET
def revision(request: HttpRequest, asset_id: str, number: int) -> HttpResponse:
    sign = get_object_or_404(SignContent, asset_id=asset_id)
    shown = get_object_or_404(sign.revisions.select_related("saved_by"), number=number)
    values = shown.field_values()
    fields = [(field_label(field), values[field]) for field in FIELD_COLUMNS]
    context = {
        "sign": sign,
        "revision": shown,
        "fields": fields,
        "is_current": number == sign.version,
    }
    return render(request, "machines/revision.html", context)
