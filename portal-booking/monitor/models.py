"""Modelos del portal (MVC: la "M"). Base de datos propia del portal; la API no se toca."""
from django.conf import settings
from django.db import models
from django.utils import timezone


class Incident(models.Model):
    """Incidencia: un problema agrupado por proveedor + booking + tipo (o por mensaje, si no hay booking)."""

    class Status(models.TextChoices):
        OPEN = "abierta", "Abierta"
        REVIEW = "en_revision", "En revisión"
        RESOLVED = "resuelta", "Resuelta"
        DISMISSED = "descartada", "Descartada"

    class Category(models.TextChoices):
        JSON = "json_invalido", "JSON inválido en consulta-bl"
        DATA = "datos_invalidos", "Datos del BL inválidos"
        REJECTED = "rechazo_proveedor", "Rechazo del proveedor"
        NO_RESPONSE = "sin_respuesta", "Sin respuesta del proveedor"
        CONNECTION = "conexion", "Error de conexión"
        GATEWAY = "db_gateway", "Error del DB Gateway"
        DUPLICATE = "duplicado", "Booking repetido en consulta-bl"
        PARTIAL = "parcial", "Enviado pero no confirmado en Oracle"
        CONSULT = "consulta", "Error en consulta de booking"
        SCRIPT = "script", "El script no pudo llamar a la API"
        OTHER = "otro", "Otro error"

    key = models.CharField(max_length=64, unique=True)
    provider = models.CharField("proveedor", max_length=40, db_index=True)
    process = models.CharField("proceso", max_length=40)
    booking = models.CharField(max_length=60, blank=True, db_index=True)
    category = models.CharField("tipo", max_length=30, choices=Category.choices)
    title = models.CharField("título", max_length=300)
    last_detail = models.TextField("último detalle", blank=True)
    first_seen = models.DateTimeField("primera vez")
    last_seen = models.DateTimeField("última vez", db_index=True)
    occurrences = models.PositiveIntegerField("ocurrencias", default=0)
    status = models.CharField("estado", max_length=20, choices=Status.choices, default=Status.OPEN, db_index=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="incidencias_asignadas", verbose_name="responsable")
    resolved_at = models.DateTimeField("resuelta el", null=True, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+", verbose_name="resuelta por")
    auto_resolved = models.BooleanField("resuelta automáticamente", default=False)

    class Meta:
        ordering = ["-last_seen"]
        verbose_name = "incidencia"
        verbose_name_plural = "incidencias"
        permissions = [("view_respaldos", "Puede ver los respaldos de envíos (datos de clientes)")]

    def __str__(self) -> str:
        return f"#{self.pk} {self.provider} {self.booking or ''} {self.get_category_display()}"

    @property
    def is_closed(self) -> bool:
        return self.status in (self.Status.RESOLVED, self.Status.DISMISSED)


class Occurrence(models.Model):
    """Una aparición de la incidencia en un log (se guardan las últimas 50 por incidencia)."""
    incident = models.ForeignKey(Incident, on_delete=models.CASCADE, related_name="occurrence_set")
    seen_at = models.DateTimeField("fecha")
    source = models.CharField("archivo", max_length=80)
    text = models.TextField("línea del log (con secretos ocultos)")

    class Meta:
        ordering = ["-seen_at"]
        indexes = [models.Index(fields=["incident", "-seen_at"])]


class IncidentNote(models.Model):
    incident = models.ForeignKey(Incident, on_delete=models.CASCADE, related_name="notes")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=timezone.now)
    text = models.TextField("comentario", max_length=4000)

    class Meta:
        ordering = ["created_at"]


class IncidentEvent(models.Model):
    """Historial: quién cambió qué y cuándo (estado, responsable, reapertura, resolución automática)."""
    incident = models.ForeignKey(Incident, on_delete=models.CASCADE, related_name="events")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=timezone.now)
    description = models.CharField(max_length=500)

    class Meta:
        ordering = ["created_at"]


class AuditEvent(models.Model):
    """Auditoría del portal (A09): ingresos, fallos de ingreso, bloqueos, consultas de respaldos, cambios."""
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    username = models.CharField(max_length=150, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    action = models.CharField(max_length=40, db_index=True)
    detail = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "evento de auditoría"
        verbose_name_plural = "auditoría"


class LoginAttempt(models.Model):
    """Intentos de ingreso, para el bloqueo por intentos fallidos (A07)."""
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    username = models.CharField(max_length=150, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True, db_index=True)
    success = models.BooleanField(default=False)

    class Meta:
        verbose_name = "intento de inicio de sesión"
        verbose_name_plural = "intentos de inicio de sesión"


class IngestState(models.Model):
    """Hasta dónde se leyó cada log de la API (para no procesar dos veces la misma línea)."""
    source = models.CharField(max_length=80, unique=True)
    offset = models.BigIntegerField(default=0)
    head = models.CharField("huella del inicio del archivo", max_length=64, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
