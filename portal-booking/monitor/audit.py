"""Auditoría del portal (A09): en la base de datos (consultable en la administración) y en logs/portal.log."""
import logging

from .models import AuditEvent

logger = logging.getLogger("portal")


def client_ip(request) -> str | None:
    # El portal escucha en 127.0.0.1; si se publica detrás de un proxy, este debe fijar REMOTE_ADDR.
    ip = request.META.get("REMOTE_ADDR")
    return ip or None


def audit(request, action: str, detail: str = "", username: str | None = None) -> None:
    user = getattr(request, "user", None)
    user = user if user is not None and user.is_authenticated else None
    name = username if username is not None else (user.get_username() if user else "")
    AuditEvent.objects.create(user=user, username=name[:150], ip=client_ip(request), action=action[:40],
                              detail=detail[:500])
    logger.info("AUDITORIA accion=%s usuario=%s ip=%s %s", action, name or "-", client_ip(request) or "-", detail)
