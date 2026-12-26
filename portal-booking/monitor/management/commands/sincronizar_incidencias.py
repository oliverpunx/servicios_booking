"""Lee lo nuevo de los logs de la API y actualiza las incidencias. Lo ejecuta la tarea programada."""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from monitor.models import AuditEvent, LoginAttempt
from monitor.services.ingest import synchronize


class Command(BaseCommand):
    help = "Sincroniza las incidencias desde los logs de la API (solo lectura)."

    def handle(self, *args, **options):
        stats = synchronize()
        # Limpieza: intentos de ingreso > 30 días y auditoría > 2 años.
        LoginAttempt.objects.filter(created_at__lt=timezone.now() - timedelta(days=30)).delete()
        AuditEvent.objects.filter(created_at__lt=timezone.now() - timedelta(days=730)).delete()
        self.stdout.write(f"archivos={stats['files']} problemas={stats['problems']} resueltas={stats['resolved']}"
                          + (f" avisos={'; '.join(stats['errors'])}" if stats["errors"] else ""))
        if stats["errors"]:
            raise SystemExit(2)
