"""Roles del portal (grupos de Django, creados con: manage.py crear_roles).

- Lector:   ve el tablero, los logs, las incidencias y la documentación.
- Operador: además cambia el estado de las incidencias, comenta, sincroniza y ve los respaldos
            (contienen datos de clientes: direcciones, consignatarios).
- Superusuario: además administra usuarios y grupos en la ruta de administración.
"""
from functools import wraps

from django.core.exceptions import PermissionDenied

PERM_EDIT = "monitor.change_incident"
PERM_BACKUPS = "monitor.view_respaldos"


def can_edit_incidents(user) -> bool:
    return user.is_active and user.has_perm(PERM_EDIT)


def can_view_backups(user) -> bool:
    return user.is_active and user.has_perm(PERM_BACKUPS)


def require(check):
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not check(request.user):
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return wrapper
    return decorator
