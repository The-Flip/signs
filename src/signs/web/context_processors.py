from django.http import HttpRequest

from signs.web.accounts.session import capabilities_of
from signs.web.routing import Capability


def capabilities(request: HttpRequest) -> dict[str, object]:
    """What the person may do, as `can.edit_signs` and so on, so pages offer only that."""
    granted = capabilities_of(request)
    return {"can": {capability.value: capability in granted for capability in Capability}}
