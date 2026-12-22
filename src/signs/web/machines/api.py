"""Sign content for programs, such as the CLI that prints signs."""

from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET

from signs.web.machines.models import SignContent


@require_GET
def sign_content(request: HttpRequest) -> JsonResponse:
    """Every sign's current content, keyed by column as templates name them."""
    return JsonResponse({"signs": [sign.columns() for sign in SignContent.objects.all()]})
