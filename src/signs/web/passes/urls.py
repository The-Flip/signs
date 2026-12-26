from datetime import timedelta

from signs.web.passes import views
from signs.web.routing import Capability, capability, path

# Passes are worth money, so someone whose capability is revoked in FlipFix loses it
# within this long, rather than when their 30-day session ends.
PRINTERS = capability(Capability.PRINT_PASSES, fresh_within=timedelta(hours=12))

urlpatterns = [
    path("", views.passes, access=PRINTERS, name="passes"),
    path("print/", views.print_run, access=PRINTERS, name="passes-print"),
    path("runs/<int:pk>/passes.pdf", views.run_pdf, access=PRINTERS, name="passes-pdf"),
]
