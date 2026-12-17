"""Respaldo en JSON de las lecturas correctas de GANZ.

Un archivo por ejecución en data/ganz/ (relativo a la carpeta del proyecto), con:
respuesta completa de GANZ, parámetros enviados a get-shipment-export y resultado
(grabado o error), se haya grabado o no. Los archivos con más de 30 días se borran.
"""
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .logging_setup import BASE_DIR

logger = logging.getLogger("ganz_api")

DATA_DIR = BASE_DIR / "data" / "ganz"
RETENTION_DAYS = 30


def _purge_old(directory: Path) -> None:
    limit = time.time() - RETENTION_DAYS * 86400
    for path in directory.glob("*.json"):
        try:
            if path.is_file() and path.stat().st_mtime < limit:
                path.unlink()
        except OSError:
            logger.warning("No se pudo borrar respaldo antiguo %s", path.name)


def save_execution(execution: dict[str, Any], bookings: list[dict[str, Any]],
                   started_at: datetime, subdir: str = "ganz", key: str = "bookings") -> str | None:
    """Guarda la ejecución si hubo al menos una lectura correcta de GANZ. Devuelve el nombre del archivo.

    Un fallo al escribir nunca detiene la sincronización: se registra y se continúa.
    """
    if not bookings:
        return None
    try:
        directory = BASE_DIR / "data" / subdir
        directory.mkdir(parents=True, exist_ok=True)
        _purge_old(directory)
        name = started_at.strftime("%Y-%m-%d_%H%M%S")
        path = directory / f"{name}.json"
        if path.exists():
            path = directory / f"{name}_{os.getpid()}.json"
        tmp = path.with_suffix(".json.tmp")
        content = {"execution": execution, key: bookings}
        tmp.write_text(json.dumps(content, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        os.replace(tmp, path)
        logger.info("Respaldo guardado archivo=%s bookings=%s", path.name, len(bookings))
        return f"data/{subdir}/{path.name}"
    except Exception as exc:
        logger.error("No se pudo guardar el respaldo GANZ: %s", type(exc).__name__)
        return None
