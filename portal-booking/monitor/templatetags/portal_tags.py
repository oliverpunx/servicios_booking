from django import template

register = template.Library()

STATUS = {"abierta": "b-red", "en_revision": "b-amber", "resuelta": "b-green", "descartada": "b-gray",
          "ok": "b-green", "con errores": "b-amber", "falló": "b-red", "deshabilitado": "b-gray",
          "sin datos": "b-gray", "created": "b-green", "exists": "b-green", "rejected": "b-red",
          "not_sent": "b-amber", "no_response": "b-red", "error": "b-red", "partial": "b-amber",
          "skipped": "b-gray"}
LEVEL = {"ERROR": "lv-error", "CRITICAL": "lv-error", "WARNING": "lv-warn", "INFO": "lv-info", "DEBUG": "lv-debug"}


@register.filter
def badge(value) -> str:
    return STATUS.get(str(value), "b-gray")


@register.filter
def level_class(value) -> str:
    return LEVEL.get(str(value), "lv-info")
