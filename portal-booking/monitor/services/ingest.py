"""Sincronización de incidencias desde los logs de la API (lectura incremental, sin tocar la API).

- api-ganz.log: cada WARNING/ERROR conocido se clasifica y se agrupa por proveedor + booking + tipo.
- sync-*.log: solo los fallos del script en sí (no pudo llamar a la API, falta API_GANZ_KEY).
- Un éxito posterior del mismo booking (BL confirmado, consulta guardada) resuelve la incidencia sola;
  si el error vuelve a aparecer después, la incidencia se reabre.
Se recuerda hasta dónde se leyó cada archivo (IngestState) y se detecta la rotación del log.
"""
import hashlib
import logging
import re
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from ..models import Incident, IncidentEvent, IngestState, Occurrence
from . import apisource
from .logreader import Entry, iter_entries

logger = logging.getLogger("portal")
OCCURRENCES_KEPT = 50
PREFIX_RE = re.compile(r"^pid=\d+\s+\S+\s+")

C = Incident.Category


@dataclass
class Finding:
    kind: str            # "problem" o "success"
    provider: str
    process: str
    booking: str = ""
    category: str = ""
    title: str = ""
    detail: str = ""
    subkey: str = ""


def norm_provider(value: str | None) -> str:
    v = " ".join((value or "").split()).upper()
    return {"GANZ": "TRANSOCEANICA", "": "(sin proveedor)", "NONE": "(sin proveedor)"}.get(v, v)


def _generic_key(text: str) -> str:
    text = re.sub(r"\b[0-9a-f]{8,}\b", "#", text)
    text = re.sub(r"\d+", "#", text)
    return text[:160]


def _last_exception_line(entry: Entry) -> str:
    for line in reversed(entry.extra):
        s = line.strip()
        if s and not s.startswith(("File ", "^", "~", "During handling", "The above exception", "Traceback")) \
                and ("Error" in s or "Exception" in s or ":" in s):
            return s[:500]
    return ""


# ---------------------------------------------------------------------------------- api-ganz.log
_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"consulta-bl devolvió varias filas distintas para booking=(?P<b>\(sin booking\)|\S+) proveedor=(?P<p>.+?) "
                r"columnas_distintas=(?P<d>.*?); no se envía"), "duplicate"),
    (re.compile(r"BL (?:falló|no enviado) booking=(?P<b>\(sin booking\)|\S+) proveedor=(?P<p>.*?) status=(?P<s>\d+)"
                r"(?: detalle=(?P<d>.*))?$"), "bl_failed"),
    (re.compile(r"BL rechazado booking=(?P<b>\(sin booking\)|\S+) proveedor=(?P<p>.*?) status=(?P<s>\d+) "
                r"proveedor_status=(?P<ps>\S+)"), "bl_rejected"),
    (re.compile(r"BL sin respuesta del proveedor booking=(?P<b>\(sin booking\)|\S+) proveedor=(?P<p>.*?) status=(?P<s>\d+)"),
     "bl_no_response"),
    (re.compile(r"BL (?:creado|existente) en (?P<p>.+?) pero (?:NO registrado|error inesperado al registrar) "
                r"booking=(?P<b>\(sin booking\)|\S+)"), "bl_partial"),
    (re.compile(r"Sync falló booking=(?P<b>\(sin booking\)|\S+) status=(?P<s>\d+)"), "ganz_consult"),
    (re.compile(r"Blue Pacific consulta falló booking=(?P<b>\(sin booking\)|\S+) status=(?P<s>\d+)"), "bp_consult"),
    (re.compile(r"Error de conexión con (?P<p>GANZ|Blue Pacific|DB Gateway) method=(?P<m>\S+) path=(?P<path>\S+)"),
     "connection"),
    (re.compile(r"(?P<p>GANZ|Blue Pacific|DB Gateway) timeout method=(?P<m>\S+) path=(?P<path>\S+)"), "timeout"),
    (re.compile(r"DB Gateway rechazó solicitud status=(?P<s>\d+) code=(?P<c>\S+) path=(?P<path>\S+) "
                r"request_id=(?P<r>\S*)"), "gateway"),
    (re.compile(r"No se pudo describir la consulta slug=(?P<slug>\S+) status=(?P<s>\d+)"), "describe"),
    # Formato anterior al envío por proveedor (solo GANZ).
    (re.compile(r"Creación de BL falló booking=(?P<b>\(sin booking\)|\S+) status=(?P<s>\d+)(?: ganz_status=(?P<gs>\S+))?"), "legacy_bl"),
]
_SUCCESS = [
    (re.compile(r"BL confirmado booking=(?P<b>\(sin booking\)|\S+) (?:proveedor=(?P<p>.*?) )?accion="), "bl"),
    (re.compile(r"Shipment (?:insert|update|mixed) booking=(?P<b>\(sin booking\)|\S+)"), "ganz_consult"),
    (re.compile(r"Blue Pacific (?:insert|update) booking=(?P<b>\(sin booking\)|\S+)"), "bp_consult"),
]
# Avisos que acompañan a otra línea ya clasificada, o que son informativos: no generan incidencia.
_IGNORE = re.compile(
    r"(GANZ rechazó solicitud|Blue Pacific rechazó solicitud|GANZ devolvió error de servidor|"
    r"Blue Pacific devolvió error de servidor|Blue Pacific POST sin status OK|deshabilitado|DESHABILITADOS|"
    r"No se pudo liberar el candado|Blue Pacific sin embarque activo|Dato de GANZ inválido)")


def classify_api(entry: Entry) -> Finding | None:
    msg = PREFIX_RE.sub("", entry.message)
    if entry.level == "INFO":
        for rx, proc in _SUCCESS:
            m = rx.search(msg)
            if m:
                if proc == "bl":
                    return Finding("success", norm_provider(m.group("p") or "TRANSOCEANICA"), "bl", m.group("b"))
                provider = "TRANSOCEANICA" if proc == "ganz_consult" else "BLUE PACIFIC"
                return Finding("success", provider, "consulta", m.group("b"))
        return None
    if entry.level not in ("WARNING", "ERROR", "CRITICAL"):
        return None
    for rx, kind in _RULES:
        m = rx.search(msg)
        if not m:
            continue
        g = m.groupdict()
        if g.get("b") == "(sin booking)":
            g["b"] = ""
        if kind == "duplicate":
            return Finding("problem", norm_provider(g["p"]), "bl", g["b"], C.DUPLICATE,
                           "consulta-bl devolvió varias filas distintas para el booking",
                           f"Columnas que difieren: {g['d']}")
        if kind == "bl_failed":
            detail = (g.get("d") or "").strip()
            if "deshabilitado" in detail:
                return None
            if "no es un JSON válido" in detail:
                cat, title = C.JSON, "containers no es un JSON válido"
            elif "no tiene HBL" in detail:
                cat, title = C.DATA, "La orden no tiene HBL en Blue Pacific"
            elif "sin integración" in detail or "vacío" in detail or "no trae la columna" in detail:
                cat, title = C.DATA, "proveedor_logistico vacío o sin integración"
            elif g["s"] == "422" or "inválidos" in detail:
                cat, title = C.DATA, "Datos del BL inválidos"
            elif g["s"] == "409" and "filas distintas" in detail:
                cat, title = C.DUPLICATE, "consulta-bl devolvió varias filas distintas para el booking"
            else:
                cat, title = C.OTHER, f"El BL no se pudo enviar (HTTP {g['s']})"
            return Finding("problem", norm_provider(g["p"]), "bl", g["b"], cat, title, detail or msg)
        if kind == "bl_rejected":
            return Finding("problem", norm_provider(g["p"]), "bl", g["b"], C.REJECTED,
                           f"El proveedor rechazó el BL (HTTP {g['ps']})", msg)
        if kind == "bl_no_response":
            return Finding("problem", norm_provider(g["p"]), "bl", g["b"], C.NO_RESPONSE,
                           "Sin respuesta del proveedor al enviar el BL: pudo haberlo recibido", msg)
        if kind == "bl_partial":
            return Finding("problem", norm_provider(g["p"]), "bl", g["b"], C.PARTIAL,
                           "BL aceptado por el proveedor pero NO confirmado en Oracle", msg)
        if kind in ("ganz_consult", "bp_consult"):
            provider = "TRANSOCEANICA" if kind == "ganz_consult" else "BLUE PACIFIC"
            return Finding("problem", provider, "consulta", g["b"], C.CONSULT,
                           f"La consulta del booking falló (HTTP {g['s']})", msg)
        if kind in ("connection", "timeout"):
            provider = norm_provider(g["p"])
            cause = _last_exception_line(entry) if kind == "connection" else "Tiempo de espera agotado"
            return Finding("problem", provider, "sistema", "", C.CONNECTION,
                           f"Error de conexión con {g['p']}", f"{msg}\n{cause}".strip(),
                           subkey=_generic_key(cause or kind))
        if kind == "describe":
            return Finding("problem", "DB GATEWAY", "sistema", "", C.GATEWAY,
                           f"No se pudo leer la definición de {g['slug']} en el DB Gateway (HTTP {g['s']})", msg,
                           subkey=f"describe|{g['slug']}")
        if kind == "legacy_bl":
            if g.get("gs"):
                return Finding("problem", "TRANSOCEANICA", "bl", g["b"], C.REJECTED,
                               f"GANZ rechazó el BL (HTTP {g['gs']})", msg)
            return Finding("problem", "TRANSOCEANICA", "bl", g["b"], C.DATA, "Datos del BL inválidos", msg)
        if kind == "gateway":
            slug = g["path"].strip("/").split("/")[1] if g["path"].count("/") >= 2 else g["path"]
            return Finding("problem", "DB GATEWAY", "sistema", "", C.GATEWAY,
                           f"El DB Gateway rechazó {slug} (código {g['c']})", msg, subkey=f"{g['c']}|{slug}")
    if _IGNORE.search(msg):
        return None
    provider = ("TRANSOCEANICA" if "GANZ" in msg else "BLUE PACIFIC" if "Blue Pacific" in msg
                else "DB GATEWAY" if "DB Gateway" in msg else "API")
    title = msg if len(msg) <= 200 else msg[:197] + "..."
    return Finding("problem", provider, "sistema", "", C.OTHER, title,
                   "\n".join([msg, _last_exception_line(entry)]).strip(), subkey=_generic_key(msg))


# ------------------------------------------------------------------------------------- sync-*.log
_SCRIPT_FAIL = re.compile(r"^(no se pudo ejecutar.*|falta la variable de entorno.*)$")  # tras "ERROR" (nivel)


def classify_script(source: str, entry: Entry) -> Finding | None:
    script = source  # "sync-bl", "sync-transoceanica", "sync-bluepacific"
    if entry.message.startswith("FIN "):
        return Finding("success", f"SCRIPT {script}", "script")
    m = _SCRIPT_FAIL.match(entry.message) if entry.level == "ERROR" else None
    if m:
        detail = m.group(1)
        return Finding("problem", f"SCRIPT {script}", "script", "", C.SCRIPT,
                       f"{script}.ps1 no pudo ejecutar el proceso", detail,
                       subkey=_generic_key(detail.split(":")[0]))
    return None


# ------------------------------------------------------------------------------------- aplicar
def incident_key(f: Finding) -> str:
    raw = f"{f.process}|{f.provider}|{f.booking.upper()}|{f.category}|{f.subkey}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def apply_problem(f: Finding, entry: Entry, source: str) -> Incident:
    key = incident_key(f)
    inc, created = Incident.objects.get_or_create(key=key, defaults={
        "provider": f.provider, "process": f.process, "booking": f.booking, "category": f.category,
        "title": f.title[:300], "last_detail": f.detail[:4000], "first_seen": entry.ts, "last_seen": entry.ts,
        "occurrences": 0})
    if created:
        IncidentEvent.objects.create(incident=inc, created_at=entry.ts, description="Incidencia detectada")
    if inc.is_closed and inc.status == Incident.Status.RESOLVED and inc.resolved_at and entry.ts > inc.resolved_at:
        inc.status = Incident.Status.OPEN
        inc.auto_resolved = False
        inc.resolved_at = None
        inc.resolved_by = None
        IncidentEvent.objects.create(incident=inc, created_at=entry.ts,
                                     description="Reabierta: el error volvió a ocurrir")
    inc.occurrences += 1
    if entry.ts >= inc.last_seen:
        inc.last_seen = entry.ts
        inc.last_detail = f.detail[:4000]
        inc.title = f.title[:300]
    inc.save()
    text = entry.message if not entry.extra else "\n".join([entry.message, *entry.extra[-8:]])
    Occurrence.objects.create(incident=inc, seen_at=entry.ts, source=source[:80], text=text[:4000])
    old = list(inc.occurrence_set.order_by("-seen_at").values_list("pk", flat=True)[OCCURRENCES_KEPT:])
    if old:
        Occurrence.objects.filter(pk__in=old).delete()
    return inc


def apply_success(f: Finding, entry: Entry) -> int:
    qs = Incident.objects.filter(provider=f.provider, process=f.process,
                                 status__in=[Incident.Status.OPEN, Incident.Status.REVIEW],
                                 last_seen__lte=entry.ts)
    if f.booking:
        qs = qs.filter(booking__iexact=f.booking)
    elif f.process != "script":
        return 0
    n = 0
    for inc in qs:
        inc.status = Incident.Status.RESOLVED
        inc.auto_resolved = True
        inc.resolved_at = entry.ts
        inc.save(update_fields=["status", "auto_resolved", "resolved_at"])
        what = "el BL se envió y confirmó" if f.process == "bl" else (
            "el booking se consultó y guardó" if f.process == "consulta" else "el script terminó una ejecución")
        IncidentEvent.objects.create(incident=inc, created_at=entry.ts,
                                     description=f"Resuelta automáticamente: {what}")
        n += 1
    return n


def _head(path) -> str:
    with path.open("rb") as fh:
        return hashlib.sha256(fh.read(256)).hexdigest()


def _sources():
    yield "api", lambda e, src: classify_api(e)
    for key in ("sync-bl", "sync-transoceanica", "sync-bluepacific"):
        yield key, (lambda e, src, key=key: classify_script(key, e))


def _process_range(path, start: int, source: str, classifier, stats: dict) -> int:
    end = start
    for entry in iter_entries(path, start):
        end = entry.end
        finding = classifier(entry, source)
        if finding is None:
            continue
        if finding.kind == "problem":
            apply_problem(finding, entry, source)
            stats["problems"] += 1
        else:
            stats["resolved"] += apply_success(finding, entry)
    return end


def synchronize() -> dict:
    """Lee lo nuevo de cada log y actualiza las incidencias. Devuelve un resumen."""
    stats = {"problems": 0, "resolved": 0, "files": 0, "errors": []}
    for source, classifier in _sources():
        try:
            path = apisource.log_path(source)
        except apisource.SourceError as exc:
            stats["errors"].append(f"{source}: {exc}")
            continue
        if not path.is_file():
            continue
        try:
            with transaction.atomic():
                state, _ = IngestState.objects.select_for_update().get_or_create(source=source)
                head = _head(path)
                size = path.stat().st_size
                start = state.offset
                if state.head and (state.head != head or size < state.offset):
                    # El archivo rotó (api-ganz.log -> .1) o se reemplazó: terminar el anterior si se encuentra.
                    if source == "api":
                        try:
                            prev = apisource.log_path("api", 1)
                            if prev.is_file() and _head(prev) == state.head:
                                _process_range(prev, state.offset, f"{source}.1", classifier, stats)
                        except apisource.SourceError:
                            pass
                    start = 0
                end = _process_range(path, start, source, classifier, stats)
                state.offset = max(end, start)
                state.head = head
                state.save()
                stats["files"] += 1
        except OSError as exc:
            stats["errors"].append(f"{source}: {type(exc).__name__}")
            logger.warning("No se pudo leer el log %s: %s", source, type(exc).__name__)
    logger.info("Sincronización de incidencias: archivos=%s problemas=%s resueltas=%s errores=%s",
                stats["files"], stats["problems"], stats["resolved"], len(stats["errors"]))
    stats["at"] = timezone.now()
    return stats
