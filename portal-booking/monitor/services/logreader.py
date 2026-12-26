"""Lectura de los logs de la API en entradas (una línea con fecha + sus líneas siguientes, p. ej. una traza).

Formatos que escribe la API:
  api-ganz.log:   2026-12-08 11:18:13,742 WARNING pid=12560 ganz_api BL falló booking=...
  sync-*.log:     2026-12-14 09:35:02 ERROR [TRANSOCEANICA] BKECGYE0044924 [422] containers no es...
  ApiBooking.*:   2026-12-11 14:22:34,011 ERROR - Failed to start service.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from django.conf import settings

from .masking import mask

LINE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:,(\d{3}))?\s+(.*)$")
PY_LEVEL_RE = re.compile(r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+(?:-\s+)?(.*)$")
SCRIPT_LEVELS = {"ERROR": "ERROR", "PARCIAL": "WARNING", "AVISO": "WARNING", "DESHABILITADO": "WARNING",
                 "OMITIDO": "WARNING"}
LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
MAX_EXTRA_LINES = 200


@dataclass
class Entry:
    ts: datetime
    level: str
    message: str
    extra: list[str] = field(default_factory=list)
    offset: int = 0          # posición en bytes del inicio de la entrada (para la sincronización)
    end: int = 0             # posición en bytes del final de la entrada

    @property
    def text(self) -> str:
        return "\n".join([self.message, *self.extra])


def _tz() -> ZoneInfo:
    return ZoneInfo(settings.TIME_ZONE)


def parse_line(line: str) -> tuple[datetime, str, str] | None:
    m = LINE_RE.match(line)
    if not m:
        return None
    try:
        ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=_tz())
    except ValueError:
        return None
    if m.group(2):
        ts = ts.replace(microsecond=int(m.group(2)) * 1000)
    rest = m.group(3)
    pm = PY_LEVEL_RE.match(rest)
    if pm:
        return ts, pm.group(1), pm.group(2)
    first = rest.split(" ", 1)[0]
    return ts, SCRIPT_LEVELS.get(first, "INFO"), rest


def iter_entries(path: Path, start: int = 0, max_bytes: int | None = None):
    """Entradas del archivo desde `start` (bytes). Con max_bytes, solo el final del archivo.

    Devuelve las entradas completas; la última se incluye solo si termina en salto de línea
    (una escritura a medias se lee en la siguiente sincronización).
    """
    size = path.stat().st_size
    if max_bytes is not None and size - start > max_bytes:
        start = size - max_bytes
        skip_partial = True
    else:
        skip_partial = False
    current: Entry | None = None
    with path.open("rb") as fh:
        fh.seek(start)
        pos = start
        if skip_partial and start > 0:
            pos += len(fh.readline())
        for raw in fh:
            line_start = pos
            pos += len(raw)
            complete = raw.endswith(b"\n")
            line = raw.decode("utf-8-sig" if line_start == 0 else "utf-8", errors="replace").rstrip("\r\n")
            parsed = parse_line(line)
            if parsed:
                if current is not None:
                    yield current
                ts, level, message = parsed
                current = Entry(ts=ts, level=level, message=mask(message), offset=line_start, end=pos)
                if not complete:
                    current = None  # línea a medio escribir: se leerá la próxima vez
                    return
            elif current is not None:
                if len(current.extra) < MAX_EXTRA_LINES:
                    current.extra.append(mask(line))
                if complete:
                    current.end = pos
            # líneas sin fecha antes de la primera entrada: se ignoran
        if current is not None:
            yield current


def tail_entries(path: Path) -> list[Entry]:
    """Entradas del final del archivo (hasta PORTAL_LOG_READ_MAX_MB), de la más nueva a la más antigua."""
    if not path.is_file():
        return []
    entries = list(iter_entries(path, 0, settings.LOG_READ_MAX_MB * 1024 * 1024))
    entries.reverse()
    return entries


def level_rank(level: str) -> int:
    return LEVELS.index(level) if level in LEVELS else 1
