"""Respaldos JSON que guarda la API en data/ (solo lectura). Contienen datos de clientes: solo Operador."""
import json
from datetime import datetime

from . import apisource
from .masking import mask_data

MAX_BACKUP_BYTES = 30 * 1024 * 1024
MAX_FILES_LISTED = 500


def list_files(key: str) -> list[dict]:
    folder = apisource.backup_dir(key)
    if not folder.is_dir():
        return []
    files = []
    for p in folder.iterdir():
        if p.is_file() and apisource.BACKUP_NAME_RE.fullmatch(p.name):
            st = p.stat()
            files.append({"name": p.name, "size": st.st_size, "mtime": datetime.fromtimestamp(st.st_mtime)})
    files.sort(key=lambda f: f["name"], reverse=True)
    return files[:MAX_FILES_LISTED]


def load(key: str, name: str) -> dict:
    path = apisource.backup_file(key, name)
    if not path.is_file():
        raise apisource.SourceError("El respaldo no existe")
    if path.stat().st_size > MAX_BACKUP_BYTES:
        raise apisource.SourceError("El respaldo es demasiado grande para mostrarlo")
    data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    if not isinstance(data, dict):
        raise apisource.SourceError("Formato de respaldo inesperado")
    items_key = apisource.BACKUP_DIRS[key][2]
    items = data.get(items_key)
    if not isinstance(items, list):
        items = data.get("bls") or data.get("bookings") or []
    return {"execution": mask_data(data.get("execution") or {}),
            "items": [mask_data(i) for i in items if isinstance(i, dict)]}


def item_summary(item: dict) -> dict:
    result = item.get("result") if isinstance(item.get("result"), dict) else {}
    status = result.get("status") or item.get("action") or item.get("ganz_action") or ""
    return {"booking": item.get("booking") or "(sin booking)",
            "proveedor": item.get("proveedor") or "",
            "action": item.get("action") or item.get("ganz_action") or "",
            "status": status,
            "detail": result.get("detail") or "",
            "sent_at": item.get("sent_at") or item.get("read_at") or ""}


def search_booking(booking: str, max_files: int = 200) -> list[dict]:
    """Busca un booking en los respaldos más recientes de cada carpeta."""
    booking = booking.strip().upper()
    hits = []
    for key in apisource.BACKUP_DIRS:
        for f in list_files(key)[:max_files]:
            try:
                data = load(key, f["name"])
            except (apisource.SourceError, ValueError, OSError):
                continue
            for idx, item in enumerate(data["items"]):
                if str(item.get("booking") or "").strip().upper() == booking:
                    hits.append({"key": key, "folder": apisource.BACKUP_DIRS[key][0], "file": f["name"],
                                 "index": idx, **item_summary(item)})
    return hits
