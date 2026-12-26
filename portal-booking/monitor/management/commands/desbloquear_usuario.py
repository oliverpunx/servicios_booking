"""Libera el bloqueo de inicio de sesión antes de que venza (borra intentos fallidos).

Como el portal solo escucha en 127.0.0.1, todos los usuarios comparten IP: si se alcanza el límite por IP
(PORTAL_LOGIN_MAX_FALLOS_IP) el bloqueo afecta a todos; en ese caso use --todos.
"""
import logging

from django.core.management.base import BaseCommand, CommandError

from monitor.models import AuditEvent, LoginAttempt

logger = logging.getLogger("portal")


class Command(BaseCommand):
    help = "Desbloquea un usuario (manage.py desbloquear_usuario <usuario>) o a todos (--todos)."

    def add_arguments(self, parser):
        parser.add_argument("usuario", nargs="?")
        parser.add_argument("--todos", action="store_true", help="Borra todos los intentos fallidos (bloqueo por IP).")

    def handle(self, *args, **opts):
        failed = LoginAttempt.objects.filter(success=False)
        if opts["todos"]:
            target = "(todos)"
        elif opts["usuario"]:
            target = opts["usuario"].strip()[:150]
            failed = failed.filter(username__iexact=target)
        else:
            raise CommandError("Indique el usuario o --todos.")
        deleted, _ = failed.delete()
        AuditEvent.objects.create(username="(consola)", action="desbloqueo", detail=f"usuario={target} intentos={deleted}")
        logger.info("AUDITORIA accion=desbloqueo usuario=%s intentos=%s (consola)", target, deleted)
        self.stdout.write(f"{target}: {deleted} intentos fallidos eliminados; ya puede ingresar.")
