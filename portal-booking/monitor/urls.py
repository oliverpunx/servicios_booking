from django.urls import path

from .views import auth, backups, dashboard, docs, incidents, logs

app_name = "monitor"

urlpatterns = [
    path("", dashboard.dashboard, name="dashboard"),
    path("ingresar/", auth.PortalLoginView.as_view(), name="login"),
    path("salir/", auth.PortalLogoutView.as_view(), name="logout"),
    path("logs/", logs.logs, name="logs"),
    path("incidencias/", incidents.incident_list, name="incident_list"),
    path("incidencias/sincronizar/", incidents.sync_now, name="sync_now"),
    path("incidencias/<int:pk>/", incidents.incident_detail, name="incident_detail"),
    path("incidencias/<int:pk>/actualizar/", incidents.incident_update, name="incident_update"),
    path("respaldos/", backups.backup_index, name="backup_index"),
    path("respaldos/buscar/", backups.backup_search, name="backup_search"),
    path("respaldos/<slug:key>/<str:name>/", backups.backup_file, name="backup_file"),
    path("respaldos/<slug:key>/<str:name>/<int:index>/", backups.backup_item, name="backup_item"),
    path("documentacion/", docs.doc_index, name="doc_index"),
    path("documentacion/<slug:key>/", docs.doc_view, name="doc_view"),
]
