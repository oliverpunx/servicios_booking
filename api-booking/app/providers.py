"""Habilitación temporal de proveedores logísticos (PROVEEDORES_DESHABILITADOS en el .env).

Un proveedor deshabilitado no recibe ninguna llamada: lo bloquean sus clientes HTTP (red de
seguridad para cualquier ruta) y los procesos lo omiten sin leer pendientes ni enviar nada.
El cambio se hace en el .env y se aplica al reiniciar la API.
"""
from typing import Any

from fastapi import HTTPException, status

from .config import get_settings, normalize_provider


class ProviderDisabledError(HTTPException):
    def __init__(self, provider: str) -> None:
        super().__init__(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                         detail=f"Proveedor deshabilitado: {provider} (PROVEEDORES_DESHABILITADOS)")
        self.provider = provider


def is_enabled(provider: str) -> bool:
    return normalize_provider(provider) not in get_settings().disabled_providers


def ensure_enabled(provider: str) -> None:
    if not is_enabled(provider):
        raise ProviderDisabledError(normalize_provider(provider))


def disabled_summary(provider: str, **extra: Any) -> dict[str, Any]:
    """Respuesta de un proceso programado cuyo proveedor está deshabilitado: no se hizo nada."""
    return {"disabled": True, "provider": normalize_provider(provider),
            "detail": "Proveedor deshabilitado (PROVEEDORES_DESHABILITADOS); no se procesó nada",
            **extra, "total": 0, "ok": 0, "errors": 0, "seconds": 0, "data_file": None, "results": []}
