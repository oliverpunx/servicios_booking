from datetime import timedelta

from django.db.models import Count, Q
from django.shortcuts import render
from django.utils import timezone

from ..models import Incident
from ..services import status


def dashboard(request):
    now = timezone.now()
    pending = Q(status__in=[Incident.Status.OPEN, Incident.Status.REVIEW])
    by_provider = (Incident.objects.values("provider")
                   .annotate(pendientes=Count("id", filter=pending),
                             nuevas_24h=Count("id", filter=Q(first_seen__gte=now - timedelta(hours=24))),
                             resueltas_7d=Count("id", filter=Q(status=Incident.Status.RESOLVED,
                                                               resolved_at__gte=now - timedelta(days=7))))
                   .order_by("provider"))
    recent = Incident.objects.filter(pending).select_related("assigned_to")[:10]
    return render(request, "monitor/dashboard.html", {
        "health": status.api_health(),
        "scripts": status.script_status(),
        "by_provider": by_provider,
        "pending_total": Incident.objects.filter(pending).count(),
        "recent": recent,
    })
