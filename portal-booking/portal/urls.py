"""Rutas del portal. La administración de Django vive en una ruta configurable (PORTAL_ADMIN_PATH)."""
from django.conf import settings
from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "Portal de monitoreo — administración"
admin.site.site_title = "Portal de monitoreo"
admin.site.index_title = "Usuarios, grupos e incidencias"

urlpatterns = [
    path(settings.ADMIN_PATH, admin.site.urls),
    path("", include("monitor.urls")),
]

handler403 = "monitor.views.errors.forbidden"
handler404 = "monitor.views.errors.not_found"
handler500 = "monitor.views.errors.server_error"
