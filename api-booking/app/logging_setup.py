"""Log del servicio: consola + archivo propio con rotación.

Usa ConcurrentRotatingFileHandler para que varios procesos (uvicorn --workers N)
escriban y roten el mismo archivo sin conflictos, también en Windows.
Los mensajes nunca incluyen credenciales, tokens ni valores de los campos.
"""
import logging
import sys
from pathlib import Path

from .config import Settings

BASE_DIR = Path(__file__).resolve().parent.parent
LOG_FORMAT = "%(asctime)s %(levelname)s pid=%(process)d %(name)s %(message)s"
_MARK = "_api_ganz_file_handler"


def resolve_log_path(log_file: str) -> Path:
    path = Path(log_file)
    return path if path.is_absolute() else BASE_DIR / path


def setup_logging(settings: Settings) -> Path | None:
    level = settings.log_level.upper()
    formatter = logging.Formatter(LOG_FORMAT)

    root = logging.getLogger()
    root.setLevel(level)
    if not any(getattr(h, "_api_ganz_console", False) for h in root.handlers):
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(formatter)
        console._api_ganz_console = True  # type: ignore[attr-defined]
        root.addHandler(console)

    if not settings.log_file:
        return None

    path = resolve_log_path(settings.log_file)
    targets = [root, logging.getLogger("uvicorn"), logging.getLogger("uvicorn.access")]
    if any(getattr(h, _MARK, False) for h in root.handlers):
        return path  # ya configurado (p. ej. recarga del módulo)
    try:
        from concurrent_log_handler import ConcurrentRotatingFileHandler

        path.parent.mkdir(parents=True, exist_ok=True)
        handler = ConcurrentRotatingFileHandler(
            str(path), mode="a", maxBytes=settings.log_max_bytes,
            backupCount=settings.log_backup_count, encoding="utf-8", use_gzip=False,
        )
    except Exception as exc:  # sin permisos de escritura, ruta inválida, etc.
        logging.getLogger("ganz_api").error(
            "No se pudo abrir el archivo de log (%s): %s. Se continúa solo con consola.",
            path, type(exc).__name__)
        return None

    handler.setFormatter(formatter)
    handler.setLevel(level)
    setattr(handler, _MARK, True)
    for logger in targets:
        logger.addHandler(handler)
    return path
