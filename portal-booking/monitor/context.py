from django.conf import settings

from .permissions import can_edit_incidents, can_view_backups


def portal(request):
    user = getattr(request, "user", None)
    auth = bool(user and user.is_authenticated)
    return {
        "PORTAL_NAME": "Portal de monitoreo — APIs GANZ y Blue Pacific",
        "user_can_edit": auth and can_edit_incidents(user),
        "user_can_backups": auth and can_view_backups(user),
        "admin_path": "/" + settings.ADMIN_PATH,
    }
