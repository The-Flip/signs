from signs.web.machines import views
from signs.web.routing import Capability, capability, path

EDITORS = capability(Capability.EDIT_SIGNS)

urlpatterns = [
    path("", views.machines, access=EDITORS, name="machines"),
    path("<str:asset_id>/", views.edit, access=EDITORS, name="machine-edit"),
    path("<str:asset_id>/preview/", views.preview, access=EDITORS, name="machine-preview"),
    path("<str:asset_id>/sign.pdf", views.sign_pdf, access=EDITORS, name="machine-sign-pdf"),
    path("<str:asset_id>/history/", views.history, access=EDITORS, name="machine-history"),
    path(
        "<str:asset_id>/history/<int:number>/",
        views.revision,
        access=EDITORS,
        name="machine-revision",
    ),
]
