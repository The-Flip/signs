from signs.web.assets import views
from signs.web.routing import Capability, capability, path

MANAGERS = capability(Capability.MANAGE_ASSETS)

urlpatterns = [
    path("", views.assets, access=MANAGERS, name="assets"),
    path("upload/", views.upload, access=MANAGERS, name="asset-upload"),
    path("delete/", views.delete, access=MANAGERS, name="asset-delete"),
    path("files/<path:path>", views.download, access=MANAGERS, name="asset-download"),
]
