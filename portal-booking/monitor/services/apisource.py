"""Acceso de SOLO LECTURA a la carpeta de la API (API_DIR).

El portal nunca abre una ruta que venga del usuario: solo nombres de una lista fija (logs, respaldos,
documentos), y verifica que la ruta final siga dentro de API_DIR (A01: sin recorrido de directorios).
"""
import re
from pathlib import Path

from django.conf import settings

# Logs que se pueden ver: clave -> (nombre visible, ruta relativa a API_DIR)
LOG_FILES: dict[str, tuple[str, str]] = {
    "api": ("API (api-ganz.log)", "logs/api-ganz.log"),
    "sync-bl": ("Envío de BL (sync-bl.log)", "logs/sync-bl.log"),
    "sync-transoceanica": ("Consulta GANZ (sync-transoceanica.log)", "logs/sync-transoceanica.log"),
    "sync-bluepacific": ("Consulta Blue Pacific (sync-bluepacific.log)", "logs/sync-bluepacific.log"),
    "servicio-err": ("Servicio Windows, errores (ApiBooking.err.log)", "logs/ApiBooking.err.log"),
    "servicio-out": ("Servicio Windows, salida (ApiBooking.out.log)", "logs/ApiBooking.out.log"),
}
ROTATED_MAX = 10  # api-ganz.log.1 ... .10

# Respaldos JSON de la API: clave -> (nombre visible, carpeta relativa, clave de la lista en el archivo)
BACKUP_DIRS: dict[str, tuple[str, str, str]] = {
    "ganz-bl": ("Envíos de BL (GANZ y Blue Pacific)", "data/ganz-bl", "bls"),
    "bluepacific": ("Consultas de Blue Pacific", "data/bluepacific", "bookings"),
    "ganz": ("Consultas de GANZ", "data/ganz", "bookings"),
}
BACKUP_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}(?:_\d{1,8})?\.json$")

DOC_FILES: dict[str, tuple[str, str]] = {
    "readme": ("API: cómo está construida y funciona (README)", "README.md"),
    "despliegue": ("API: guía de despliegue (DESPLIEGUE)", "DESPLIEGUE.md"),
}


class SourceError(Exception):
    pass


def api_dir() -> Path:
    return Path(settings.API_DIR)


def _inside(path: Path) -> Path:
    base = api_dir().resolve()
    resolved = path.resolve()
    if resolved != base and base not in resolved.parents:
        raise SourceError("Ruta fuera de la carpeta de la API")
    return resolved


def log_path(key: str, rotated: int = 0) -> Path:
    if key not in LOG_FILES:
        raise SourceError("Log no permitido")
    if rotated and (key != "api" or not 1 <= rotated <= ROTATED_MAX):
        raise SourceError("Archivo rotado no permitido")
    rel = LOG_FILES[key][1] + (f".{rotated}" if rotated else "")
    return _inside(api_dir() / rel)


def available_rotations() -> list[int]:
    out = []
    for n in range(1, ROTATED_MAX + 1):
        try:
            if log_path("api", n).is_file():
                out.append(n)
        except SourceError:
            pass
    return out


def backup_dir(key: str) -> Path:
    if key not in BACKUP_DIRS:
        raise SourceError("Carpeta de respaldos no permitida")
    return _inside(api_dir() / BACKUP_DIRS[key][1])


def backup_file(key: str, name: str) -> Path:
    if not BACKUP_NAME_RE.fullmatch(name or ""):
        raise SourceError("Nombre de respaldo no válido")
    path = _inside(backup_dir(key) / name)
    if path.parent != backup_dir(key):
        raise SourceError("Nombre de respaldo no válido")
    return path


def doc_path(key: str) -> Path:
    if key not in DOC_FILES:
        raise SourceError("Documento no permitido")
    return _inside(api_dir() / DOC_FILES[key][1])
