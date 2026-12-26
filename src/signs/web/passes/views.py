"""Printing passes, the run log, and each run's PDF."""

import logging
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.core.files.base import ContentFile
from django.db import DatabaseError
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from signs.passes import AVERY_16431, print_passes
from signs.problems import PassDataError, RenderError, TemplateCheckError
from signs.render import describe_problems
from signs.serials import format_serial
from signs.web.accounts.session import signed_in_user
from signs.web.assets.models import Asset
from signs.web.assets.storing import STORAGE_ERRORS, AssetError, copy_with_folder
from signs.web.passes.counting import DatabaseCounter, the_counter
from signs.web.passes.forms import PassForm
from signs.web.passes.models import LoggedRun

logger = logging.getLogger(__name__)


@require_GET
def passes(request: HttpRequest) -> HttpResponse:
    """The run log, and the form for the next run or, with `?reprint=`, a reprint."""
    reprinting = request.GET.get("reprint")
    if reprinting:
        if not (reprinting.isascii() and reprinting.isdigit()):
            raise Http404("No such run")
        run = get_object_or_404(LoggedRun, pk=reprinting)
        form = PassForm(initial={**reprint_of(run), "reprint": True})
    else:
        form = PassForm(initial={"recipient": signed_in_user(request).display_name})
    return passes_page(request, form, reprinting=bool(reprinting))


def reprint_of(run: LoggedRun) -> dict[str, object]:
    """A reprint of every sheet in a run, which can be cut down to the sheets that jammed."""
    return {
        "first": run.first,
        "sheets": math.ceil(run.passes / AVERY_16431.per_sheet),
        "recipient": run.recipient,
        "message": f"Reprint of {run.first_serial} to {run.last_serial}",
    }


def passes_page(
    request: HttpRequest,
    form: PassForm,
    *,
    reprinting: bool = False,
    problems: list[str] | None = None,
    status: int = 200,
) -> HttpResponse:
    counter = the_counter()
    context = {
        "form": form,
        "reprinting": reprinting,
        "problems": problems or [],
        "next_serial": format_serial(counter.next_serial) if counter else None,
        "has_template": pass_template_asset() is not None,
        "runs": LoggedRun.objects.select_related("printed_by").order_by("-id"),
    }
    return render(request, "passes/list.html", context, status=status)


def pass_template_asset() -> Asset | None:
    """The uploaded Inkscape template passes are printed from, or None if there's none."""
    configured = settings.SIGNS_PASS_TEMPLATE_ASSET
    return Asset.objects.filter(path=configured).first() if configured else None


@require_http_methods(["GET", "POST"])
def print_run(request: HttpRequest) -> HttpResponseBase:
    """Print a run, log it, and keep its PDF, then show it in the log.

    A GET lands here after a stale sign-in sent a POST through FlipFix again, which
    drops the form, so it goes back to the page to print from.
    """
    if request.method == "GET":
        return redirect("passes")
    form = PassForm(request.POST)
    reprinting = request.POST.get("reprint") == "on"
    if not form.is_valid():
        return passes_page(request, form, reprinting=reprinting, status=400)
    template_asset = pass_template_asset()
    if template_asset is None:
        form.add_error(None, "There's no pass template yet, so nothing was printed.")
        return passes_page(request, form, reprinting=reprinting, status=503)
    counter = DatabaseCounter(signed_in_user(request))
    try:
        with TemporaryDirectory(prefix="signs-passes-") as work:
            (Path(work) / "template").mkdir()
            template = copy_with_folder(template_asset.path, Path(work) / "template")
            output = Path(work) / "passes.pdf"
            now = timezone.localtime().replace(microsecond=0)
            print_passes(template, output, form.order(), counter, now)
            pdf = output.read_bytes()
            run = counter.logged_run
            if run is None:
                raise RenderError("Passes printed without their run being logged")
    except TemplateCheckError as error:
        problems = describe_problems(error.problems)
        return passes_page(request, form, reprinting=reprinting, problems=problems, status=422)
    except PassDataError as error:
        form.add_error(None, str(error))
        return passes_page(request, form, reprinting=reprinting, status=400)
    except RenderError, AssetError, OSError:
        logger.exception("Could not print passes")
        if counter.logged_run is None:
            form.add_error(None, "The passes couldn't be printed, and no serials were used.")
        else:
            used = f"Serials {counter.logged_run.first_serial} to {counter.logged_run.last_serial}"
            form.add_error(None, f"{used} were used, but their PDF was lost, so reprint them.")
        return passes_page(request, form, reprinting=reprinting, status=500)
    return keep_pdf(request, run, pdf)


def keep_pdf(request: HttpRequest, run: LoggedRun, pdf: bytes) -> HttpResponseBase:
    """Keep the run's PDF, or if storage won't take it, hand it over now instead."""
    printed = f"Printed {run.passes} passes, {run.first_serial} to {run.last_serial}"
    try:
        run.pdf.save(f"passes/{uuid4().hex}.pdf", ContentFile(pdf), save=False)
        run.save(update_fields=["pdf"])
    except (*STORAGE_ERRORS, DatabaseError):
        logger.exception("Couldn't keep the PDF of passes %s", run)
        # The serials are used, so these passes must not be lost with the response.
        return pdf_response(pdf, run)
    messages.success(request, f"{printed}.")
    return redirect("passes")


@require_GET
def run_pdf(request: HttpRequest, pk: int) -> HttpResponseBase:
    run = get_object_or_404(LoggedRun, pk=pk)
    if not run.pdf:
        raise Http404("That run's PDF wasn't kept")
    try:
        content = run.pdf.open("rb")
    except FileNotFoundError as error:
        raise Http404("That run's PDF is missing from storage") from error
    except STORAGE_ERRORS:
        return storage_unavailable(run)
    try:
        return FileResponse(content, filename=pdf_name(run), content_type="application/pdf")
    except STORAGE_ERRORS:
        content.close()
        return storage_unavailable(run)


def pdf_name(run: LoggedRun) -> str:
    return f"passes-{run.first_serial}-{run.last_serial}.pdf"


def pdf_response(pdf: bytes, run: LoggedRun) -> HttpResponse:
    return HttpResponse(
        pdf,
        content_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{pdf_name(run)}"',
            "Cache-Control": "no-store",
        },
    )


def storage_unavailable(run: LoggedRun) -> HttpResponse:
    logger.exception("Couldn't read the PDF of passes %s from storage", run)
    return HttpResponse("Storage isn't answering. Try again soon.", status=503)
