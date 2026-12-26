from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from ..audit import audit
from ..forms import IncidentFilterForm, IncidentUpdateForm
from ..models import Incident, IncidentEvent, IncidentNote
from ..permissions import can_edit_incidents, require
from ..services.ingest import synchronize


def incident_list(request):
    form = IncidentFilterForm(request.GET or None)
    data = form.cleaned_data if form.is_valid() else {}
    qs = Incident.objects.select_related("assigned_to")
    estado = data.get("estado") or ""
    if estado == "":
        qs = qs.filter(status__in=[Incident.Status.OPEN, Incident.Status.REVIEW])
    elif estado != "todas":
        qs = qs.filter(status=estado)
    if data.get("proveedor"):
        qs = qs.filter(provider__icontains=data["proveedor"])
    if data.get("tipo"):
        qs = qs.filter(category=data["tipo"])
    if data.get("booking"):
        qs = qs.filter(booking__icontains=data["booking"].strip())
    providers = Incident.objects.order_by("provider").values_list("provider", flat=True).distinct()
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "monitor/incident_list.html",
                  {"form": form, "page": page, "providers": providers, "query": query.urlencode()})


def incident_detail(request, pk: int):
    inc = get_object_or_404(Incident.objects.select_related("assigned_to", "resolved_by"), pk=pk)
    form = IncidentUpdateForm(initial={"status": inc.status, "assigned_to": inc.assigned_to})
    return render(request, "monitor/incident_detail.html", {
        "inc": inc, "form": form, "occurrences": inc.occurrence_set.all()[:50],
        "notes": inc.notes.select_related("author"), "events": inc.events.select_related("user"),
    })


@require_POST
@require(can_edit_incidents)
def incident_update(request, pk: int):
    inc = get_object_or_404(Incident, pk=pk)
    form = IncidentUpdateForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Revise los datos del formulario.")
        return redirect("monitor:incident_detail", pk=pk)
    changes = []
    with transaction.atomic():
        new_status = form.cleaned_data["status"]
        if new_status != inc.status:
            changes.append(f"Estado: {inc.get_status_display()} → {Incident.Status(new_status).label}")
            inc.status = new_status
            if new_status in (Incident.Status.RESOLVED, Incident.Status.DISMISSED):
                inc.resolved_at, inc.resolved_by, inc.auto_resolved = timezone.now(), request.user, False
            else:
                inc.resolved_at, inc.resolved_by, inc.auto_resolved = None, None, False
        new_user = form.cleaned_data["assigned_to"]
        if new_user != inc.assigned_to:
            changes.append(f"Responsable: {inc.assigned_to or '—'} → {new_user or '—'}")
            inc.assigned_to = new_user
        if changes:
            inc.save()
            for c in changes:
                IncidentEvent.objects.create(incident=inc, user=request.user, description=c)
        note = form.cleaned_data["note"].strip()
        if note:
            IncidentNote.objects.create(incident=inc, author=request.user, text=note)
            changes.append("comentario")
    if changes:
        audit(request, "incidencia", f"#{inc.pk}: " + "; ".join(changes))
        messages.success(request, "Incidencia actualizada.")
    else:
        messages.info(request, "No hubo cambios.")
    return redirect("monitor:incident_detail", pk=pk)


@require_POST
@require(can_edit_incidents)
def sync_now(request):
    stats = synchronize()
    audit(request, "sincronizar", f"problemas={stats['problems']} resueltas={stats['resolved']}")
    if stats["errors"]:
        messages.warning(request, "Sincronización con avisos: " + "; ".join(stats["errors"]))
    else:
        messages.success(request, f"Sincronizado: {stats['problems']} errores leídos, "
                                  f"{stats['resolved']} incidencias resueltas automáticamente.")
    target = "monitor:dashboard" if request.POST.get("next_page") == "dashboard" else "monitor:incident_list"
    return redirect(target)
