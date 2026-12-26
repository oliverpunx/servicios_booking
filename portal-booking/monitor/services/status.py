"""Estado para el tablero: la API responde?, últimas ejecuciones de cada script (desde sus logs)."""
import re
import urllib.error
import urllib.request
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from . import apisource
from .logreader import tail_entries

SCRIPTS = [("sync-transoceanica", "Consulta GANZ"), ("sync-bluepacific", "Consulta Blue Pacific"),
           ("sync-bl", "Envío de BL")]
FIN_NUM = re.compile(r"(\w+)=(\d+)")


def api_health() -> dict:
    """GET a la API local (solo API_HEALTH_URL, validada en settings: 127.0.0.1/localhost)."""
    try:
        with urllib.request.urlopen(settings.API_HEALTH_URL, timeout=3) as resp:  # noqa: S310 (URL fija)
            return {"ok": resp.status == 200, "detail": f"HTTP {resp.status}"}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "detail": f"HTTP {exc.code}"}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return {"ok": False, "detail": f"No responde ({type(reason).__name__})"}


def script_status() -> list[dict]:
    now = timezone.now()
    out = []
    for key, label in SCRIPTS:
        row = {"key": key, "label": label, "last": None, "last_text": "", "runs_24h": 0, "errors_24h": 0,
               "status": "sin datos"}
        try:
            entries = tail_entries(apisource.log_path(key))
        except apisource.SourceError:
            entries = []
        for e in entries:  # de la más nueva a la más antigua
            if e.message.startswith("FIN deshabilitado"):
                if row["last"] is None:
                    row["last"], row["last_text"], row["status"] = e.ts, e.message, "deshabilitado"
            elif e.message.startswith("FIN"):
                nums = {k: int(v) for k, v in FIN_NUM.findall(e.message)}
                if row["last"] is None:
                    row["last"], row["last_text"] = e.ts, e.message
                    row["status"] = "con errores" if nums.get("error", 0) or nums.get("parcial", 0) else "ok"
                if now - e.ts <= timedelta(hours=24):
                    row["runs_24h"] += 1
                    row["errors_24h"] += nums.get("error", 0) + nums.get("parcial", 0)
            elif e.level == "ERROR" and e.message.startswith(("no se pudo ejecutar", "falta la variable")):
                if row["last"] is None:
                    row["last"], row["last_text"], row["status"] = e.ts, e.message, "falló"
                if now - e.ts <= timedelta(hours=24):
                    row["runs_24h"] += 1
            if e.ts < now - timedelta(days=2) and row["last"] is not None:
                break
        if row["last"] and now - row["last"] > timedelta(hours=2) and row["status"] != "deshabilitado":
            row["stale"] = True
        out.append(row)
    return out
