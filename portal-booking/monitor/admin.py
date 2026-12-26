"""Administración (ruta PORTAL_ADMIN_PATH): solo superusuarios. Usuarios, grupos, incidencias y auditoría."""
from django.contrib import admin

from .models import AuditEvent, Incident, IncidentEvent, IncidentNote, LoginAttempt


def _superuser_only(request) -> bool:
    return request.user.is_active and request.user.is_superuser


admin.site.has_permission = _superuser_only


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class NoteInline(admin.TabularInline):
    model = IncidentNote
    extra = 0
    readonly_fields = ("author", "created_at", "text")
    can_delete = False


class EventInline(admin.TabularInline):
    model = IncidentEvent
    extra = 0
    readonly_fields = ("user", "created_at", "description")
    can_delete = False


@admin.register(Incident)
class IncidentAdmin(admin.ModelAdmin):
    list_display = ("id", "provider", "booking", "category", "status", "occurrences", "last_seen", "assigned_to")
    list_filter = ("status", "provider", "category")
    search_fields = ("booking", "title", "last_detail")
    readonly_fields = ("key", "provider", "process", "booking", "category", "title", "last_detail", "first_seen",
                       "last_seen", "occurrences", "resolved_at", "resolved_by", "auto_resolved")
    inlines = [NoteInline, EventInline]

    def has_add_permission(self, request):
        return False


@admin.register(AuditEvent)
class AuditEventAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "username", "ip", "action", "detail")
    list_filter = ("action",)
    search_fields = ("username", "detail")


@admin.register(LoginAttempt)
class LoginAttemptAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "username", "ip", "success")
    list_filter = ("success",)
    search_fields = ("username",)
