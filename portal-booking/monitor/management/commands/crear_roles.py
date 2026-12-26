"""Crea o actualiza los grupos Lector y Operador con sus permisos. Se puede ejecutar varias veces."""
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand

ROLES = {
    "Lector": ["view_incident"],
    "Operador": ["view_incident", "change_incident", "view_respaldos"],
}


class Command(BaseCommand):
    help = "Crea/actualiza los roles del portal (Lector, Operador)."

    def handle(self, *args, **options):
        for name, codenames in ROLES.items():
            group, _ = Group.objects.get_or_create(name=name)
            perms = list(Permission.objects.filter(content_type__app_label="monitor", codename__in=codenames))
            missing = set(codenames) - {p.codename for p in perms}
            if missing:
                self.stderr.write(f"Faltan permisos {missing}: ejecute primero 'migrate'.")
            group.permissions.set(perms)
            self.stdout.write(f"Rol {name}: {', '.join(sorted(p.codename for p in perms))}")
