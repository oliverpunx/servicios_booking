"""Proceso de creación/envío de BL (consulta-bl), enrutado por proveedor logístico.

1. consulta-bl (DB Gateway, lectura, sin parámetros) -> TODOS los BL pendientes, de cualquier proveedor.
   Una fila por BL; columnas con el mismo nombre que los campos del BL de GANZ, más
   `proveedor_logistico` (campo clave) y, para Blue Pacific, `numero_factura` y `temperatura`.
   `containers` es texto con un JSON (lista de contenedores).
2. Cada fila se envía al proveedor de su `proveedor_logistico` (ver PROVIDERS):
   - GANZ_PROVEEDOR_LOGISTICO (TRANSOCEANICA): esquema BLIn -> POST GANZ_BL_URL.
     "Ya existe" (GANZ_BL_EXISTS_*) se confirma sin crear otro.
   - BP_PROVEEDOR_LOGISTICO (BLUE PACIFIC): columnas mapeadas a Blue Pacific (bluepacific_sync.
     build_bp_bl) -> GET por booking (HBL) -> POST por HBL; éxito = status OK.
   - Otro valor o vacío: error; no se envía ni se confirma (queda pendiente).
   - Proveedor en PROVEEDORES_DESHABILITADOS: `skipped`; no se envía ni se confirma (queda pendiente).
3. Solo si el proveedor lo aceptó: DBGW_BL_RESULT_SLUG (confirma-bl, el mismo para todos) registra en
   Oracle. Parámetros por nombre: tstamp, columnas de la fila (incluido proveedor_logistico) y campos
   de la respuesta del proveedor (en Blue Pacific también `hbl`).

Un BL que falla no detiene a los demás. Mismo esquema de logs y respaldo JSON que shipments.
Para agregar otro proveedor: una función de envío y su entrada en PROVIDERS.
"""
import hashlib
import json
import logging
import time
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from pydantic import ValidationError

from .bluepacific_client import BluePacificError, bluepacific_client
from .bluepacific_sync import _bp_message, build_bp_bl, get_hbl
from .config import get_settings, normalize_provider
from .dbgateway_client import dbgateway_client
from .ganz_client import GanzError, ganz_client
from .ganz_snapshot import save_execution
from .json_tools import parse_containers
from .providers import is_enabled
from .schemas import BLIn
from .shipments_sync import ECUADOR_TZ, PROVIDER_PARAM, _coerce, current_tstamp

logger = logging.getLogger("ganz_api")

BL_FIELDS: tuple[str, ...] = tuple(BLIn.model_fields)
# Campos de texto del BL que, si vienen en NULL desde consulta-bl, se envían como texto vacío.
NULL_AS_EMPTY = frozenset({"info_notify", "info_notify_extra"})
# Campos numéricos de cada contenedor: se aceptan como texto, también con coma decimal ("1234,50").
CONTAINER_INT_FIELDS = frozenset({"num_bultos", "num_paquetes"})
CONTAINER_NUM_FIELDS = frozenset({"peso_neto", "peso_bruto", "measurement"})


def _to_number(value: Any, as_int: bool) -> Any:
    """'1234,50' -> 1234.5; '2' o '2,0' -> 2 en campos enteros. Si no se puede, se deja igual
    y la validación indica el campo."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    try:
        number = float(text)
    except ValueError:
        return value
    if as_int:
        return int(number) if number.is_integer() else value
    return number


def _normalize_containers(containers: Any) -> Any:
    if not isinstance(containers, list):
        return containers
    out = []
    for item in containers:
        if isinstance(item, dict):
            item = {k: (_to_number(v, k in CONTAINER_INT_FIELDS)
                        if k in CONTAINER_INT_FIELDS or k in CONTAINER_NUM_FIELDS else v)
                    for k, v in item.items()}
        out.append(item)
    return out


def _ensure_configured() -> None:
    dbgateway_client.ensure_configured()
    if not get_settings().dbgw_bl_result_slug:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Configure DBGW_BL_RESULT_SLUG (slug que registra el BL creado) antes de crear BL",
        )


def _validation_detail(exc: ValidationError) -> str:
    # Solo ubicación y motivo; nunca los valores recibidos.
    parts = []
    for err in exc.errors()[:10]:
        loc = ".".join(str(x) for x in err.get("loc", ()))
        parts.append(f"{loc}: {err.get('msg', 'inválido')}")
    return "; ".join(parts)


def build_bl(row: dict[str, Any]) -> BLIn:
    """Arma el BL a partir de una fila de consulta-bl (columnas = campos del BL)."""
    lowered = {str(k).lower(): v for k, v in row.items()}
    data: dict[str, Any] = {}
    for field in BL_FIELDS:
        if field not in lowered:
            continue  # la validación lo reporta como faltante
        value = lowered[field]
        if field == "containers":
            if isinstance(value, str):
                # Acepta saltos de línea reales (CHR(10) de Oracle) dentro de los textos; otro error de formato
                # -> 422 con el motivo, la posición y el campo (sin valores).
                value = parse_containers(value)
            if isinstance(value, dict):
                value = [value]
            value = _normalize_containers(value)
        elif value is None and field in NULL_AS_EMPTY:
            value = ""
        elif value is not None and not isinstance(value, str):
            value = str(value)
        data[field] = value
    try:
        return BLIn.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=f"Datos del BL inválidos: {_validation_detail(exc)}")


def bl_already_exists(exc: GanzError) -> bool:
    """True si el error de GANZ coincide con lo configurado para 'BL ya existe'.

    Desactivado mientras GANZ_BL_EXISTS_STATUS y GANZ_BL_EXISTS_TEXT estén vacíos.
    """
    settings = get_settings()
    status_cfg, text_cfg = settings.ganz_bl_exists_status, settings.ganz_bl_exists_text.strip()
    if status_cfg is None and not text_cfg:
        return False
    if status_cfg is not None and exc.upstream_status != status_cfg:
        return False
    if text_cfg and text_cfg.lower() not in exc.upstream_body.lower():
        return False
    return True


def _json_or_none(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def ganz_message(exc: GanzError) -> str | None:
    """Código y mensaje de error de GANZ, recortado. Solo fuera de producción (puede contener datos)."""
    if get_settings().environment == "production":
        return None
    body = _json_or_none(exc.upstream_body)
    if isinstance(body, dict):
        code = str(body.get("code") or "").strip()
        msg = str(body.get("message") or body.get("error") or "").strip()
        text = f"{code}: {msg}" if code and msg else (code or msg)
    else:
        text = exc.upstream_body.strip()
    text = " ".join(text.split())[:300]
    return text or None


def _flatten_response(payload: Any) -> dict[str, Any]:
    """Campos simples de la respuesta del proveedor (nivel superior y dentro de `data`)."""
    out: dict[str, Any] = {}
    for source in (payload, payload.get("data") if isinstance(payload, dict) else None):
        if isinstance(source, dict):
            for k, v in source.items():
                if not isinstance(v, (dict, list)):
                    out.setdefault(str(k).lower(), v)
    return out


def build_result_params(param_types: dict[str, str] | None, tstamp: str,
                        row: dict[str, Any], ganz_payload: Any) -> dict[str, Any]:
    """Parámetros del slug de registro: tstamp, columnas de consulta-bl, respuesta de GANZ."""
    row_l = {str(k).lower(): v for k, v in row.items()}
    resp_l = _flatten_response(ganz_payload)
    if param_types is None:  # sin descripción del slug: todo lo disponible
        param_types = {k: None for k in {**resp_l, **row_l}}  # type: ignore[assignment]
        param_types["tstamp"] = None  # type: ignore[index]
    params: dict[str, Any] = {}
    unsupported: list[str] = []
    for name, ptype in param_types.items():
        key = name.lower()
        if key == "tstamp":
            params[name] = tstamp
        elif key in row_l:
            params[name] = _coerce(name, row_l[key], ptype)
        elif key in resp_l:
            params[name] = _coerce(name, resp_l[key], ptype)
        else:
            unsupported.append(name)
    if unsupported:
        names = ", ".join(sorted(unsupported))
        logger.error("El slug de registro de BL declara parámetros sin origen: %s", names)
        raise HTTPException(status_code=500, detail=(
            "El slug de registro pide parámetros que no vienen de consulta-bl ni de la respuesta "
            f"del proveedor ({names})"))
    return params


def _key(booking: str, params: dict[str, Any]) -> str:
    digest = hashlib.sha256(json.dumps({"booking": booking, "params": params}, sort_keys=True,
                                       ensure_ascii=False, default=str).encode()).hexdigest()
    return f"bl-{digest[:48]}"


def _booking_key(row: dict[str, Any]) -> tuple[str, str] | None:
    """(proveedor, booking) normalizados; None si la fila no trae booking."""
    row_l = {str(k).lower(): v for k, v in row.items()}
    booking = " ".join(str(row_l.get("booking") or "").split()).upper()
    return (normalize_provider(row_l.get(PROVIDER_PARAM)), booking) if booking else None


def _duplicated_bookings(items: list[dict[str, Any]]) -> dict[tuple[str, str], list[str]]:
    """Bookings con más de una fila DISTINTA en consulta-bl (las idénticas ya se unificaron).

    Devuelve {(proveedor, booking): columnas cuyos valores difieren entre esas filas}. Esas filas no se
    envían: con varias versiones del mismo BL no se sabe cuál es la correcta, y enviarlas todas duplicaría
    el envío (en Blue Pacific, un correo con el BL draft por cada POST) y la confirmación.
    """
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in items:
        key = _booking_key(row)
        if key is not None:
            groups.setdefault(key, []).append(row)
    out: dict[tuple[str, str], list[str]] = {}
    for key, group in groups.items():
        if len(group) > 1:
            lowered = [{str(k).lower(): v for k, v in r.items()} for r in group]
            columns = sorted({c for r in lowered for c in r})
            out[key] = [c for c in columns if len({json.dumps(r.get(c), sort_keys=True, default=str)
                                                    for r in lowered}) > 1]
    return out


def _unique_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for row in rows:
        seen.setdefault(json.dumps(row, sort_keys=True, default=str), row)
    return list(seen.values())


class _Sent:
    """Resultado de un envío aceptado por el proveedor. `calls`: intercambios HTTP exactos (Blue Pacific)."""
    def __init__(self, action: str, body: dict[str, Any], response: Any, extra: dict[str, Any] | None = None,
                 calls: list[dict[str, Any]] | None = None):
        self.action, self.body, self.response, self.extra, self.calls = action, body, response, extra or {}, calls


class _Rejected(Exception):
    """El BL no fue aceptado (rechazo del proveedor o no se pudo enviar): se conserva para el respaldo
    lo que se armó, lo que se envió y lo que respondió el proveedor."""
    def __init__(self, exc: HTTPException, body: dict[str, Any] | None, error: dict[str, Any],
                 extra: dict[str, Any], calls: list[dict[str, Any]] | None = None, outcome: str | None = None):
        super().__init__(str(exc.detail))
        self.exc, self.body, self.error, self.extra, self.calls = exc, body, error, extra, calls
        self._outcome = outcome

    @property
    def outcome(self) -> str:
        """rejected: el proveedor respondió con error; no_response: se intentó enviar pero no hubo respuesta
        (timeout/conexión: pudo haberlo recibido); not_sent: no llegó a enviarse."""
        if self._outcome:
            return self._outcome
        if self.calls is None:  # GANZ: _Rejected solo cuando GANZ respondió con error
            return "rejected" if self.body is not None else "not_sent"
        posts = [c for c in self.calls if c.get("method") == "POST"]
        if any("status" in c for c in posts):
            return "rejected"
        return "no_response" if posts else "not_sent"


async def _send_ganz(row: dict[str, Any], booking: str) -> _Sent:
    settings = get_settings()
    try:
        body = build_bl(row).model_dump()
    except HTTPException as exc:
        # Datos inválidos en consulta-bl: no se envía; queda en el respaldo con su fila de origen.
        raise _Rejected(exc, None, {"detail": str(exc.detail)}, {}, outcome="not_sent")
    try:
        payload = await ganz_client.call("POST", settings.ganz_bl_url, json_body=body)
        logger.info("BL creado en GANZ booking=%s contenedores=%s", booking, len(body["containers"]))
        return _Sent("created", body, payload)
    except GanzError as gexc:
        if bl_already_exists(gexc):
            # GANZ indica que el BL ya existe: no se crea otro; se confirma en Oracle.
            logger.info("BL ya existe en GANZ booking=%s status=%s; se confirma sin crear",
                        booking, gexc.upstream_status)
            return _Sent("exists", body, _json_or_none(gexc.upstream_body))
        raise _Rejected(gexc, body, {"status": gexc.upstream_status,
                                     "response": _json_or_none(gexc.upstream_body) or gexc.upstream_body}, {})
    except HTTPException as exc:
        # Sin respuesta de GANZ (timeout 504 / conexión 502): pudo haberlo recibido. Otro (p. ej. configuración):
        # no se envió.
        raise _Rejected(exc, body, {"detail": str(exc.detail)}, {},
                        outcome="no_response" if exc.status_code in (502, 504) else "not_sent")


async def _send_bluepacific(row: dict[str, Any], booking: str) -> _Sent:
    bluepacific_client.ensure_configured()
    calls: list[dict[str, Any]] = []  # GET (HBL) y POST (BL) exactos, para el respaldo
    body: dict[str, Any] | None = None
    hbl: str | None = None
    try:
        body = build_bp_bl(row).model_dump()
        hbl = await get_hbl(body["Booking"], trace=calls)
        response = await bluepacific_client.update_order(hbl, body, trace=calls)
    except HTTPException as exc:
        if isinstance(exc, BluePacificError):
            error = {"status": exc.upstream_status,
                     "response": _json_or_none(exc.upstream_body) or exc.upstream_body}
        else:
            error = {"detail": str(exc.detail)}
        raise _Rejected(exc, body, error, {"hbl": hbl} if hbl else {}, calls)
    logger.info("BL enviado a Blue Pacific booking=%s hbl=%s contenedores=%s",
                booking, hbl, len(body["ListaContenedores"]))
    # hbl queda disponible para los parámetros de confirma-bl.
    return _Sent("created", body, {"hbl": hbl, **(response or {})}, {"hbl": hbl}, calls)


def _providers() -> dict[str, Any]:
    """proveedor_logistico (normalizado) -> función de envío."""
    settings = get_settings()
    return {
        normalize_provider(settings.ganz_proveedor_logistico): _send_ganz,
        normalize_provider(settings.bp_proveedor_logistico): _send_bluepacific,
    }


def _provider_error(entry: dict[str, Any], exc: HTTPException) -> None:
    entry.update(status="error", http_status=exc.status_code, detail=str(exc.detail))
    if isinstance(exc, GanzError):
        entry["ganz_status"] = exc.upstream_status
        message = ganz_message(exc)
        if message:
            entry["ganz_message"] = message
    elif isinstance(exc, BluePacificError):
        entry["bp_status"] = exc.upstream_status
        message = _bp_message(exc)
        if message:
            entry["bp_message"] = message


async def sync_pending_bls() -> dict[str, Any]:
    _ensure_configured()
    settings = get_settings()
    started = time.monotonic()
    started_at = datetime.now(ECUADOR_TZ)
    source_slug, result_slug = settings.dbgw_bl_source_slug, settings.dbgw_bl_result_slug
    providers = _providers()

    rows = await dbgateway_client.read_all(source_slug, params={}, max_rows=settings.sync_max_bookings)
    items = _unique_rows(rows)
    logger.info("BL pendientes leídos slug=%s filas=%s columnas=%s", source_slug, len(rows),
                sorted(rows[0]) if rows else [])
    duplicated = _duplicated_bookings(items)
    for (dup_provider, dup_booking), diff in duplicated.items():
        logger.warning("consulta-bl devolvió varias filas distintas para booking=%s proveedor=%s "
                       "columnas_distintas=%s; no se envía", dup_booking, dup_provider or "(vacío)", diff)
    result_types = await dbgateway_client.get_param_types(result_slug)

    results: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    for row in items:
        row_l = {str(k).lower(): v for k, v in row.items()}
        booking = str(row_l.get("booking") or "").strip()[:40] or "(sin booking)"
        provider = normalize_provider(row_l.get(PROVIDER_PARAM))
        entry: dict[str, Any] = {"booking": booking, "proveedor": provider or None}
        dup_key = _booking_key(row)
        if dup_key in duplicated:
            n = sum(1 for r in items if _booking_key(r) == dup_key)
            entry.update(status="error", http_status=409, detail=(
                f"consulta-bl devolvió {n} filas distintas para este booking (difieren: "
                f"{', '.join(duplicated[dup_key]) or 'n/d'}); no se envía para evitar envíos duplicados. "
                "Corregir consulta-bl para que devuelva una sola fila por booking"))
            results.append(entry)
            snapshots.append({"booking": booking, "proveedor": provider, "source_row": row,
                              "sent_at": datetime.now(ECUADOR_TZ).isoformat(timespec="seconds"),
                              "action": "not_sent", "provider_error": {"detail": entry["detail"]},
                              "result": {k: v for k, v in entry.items() if k != "booking"}})
            continue
        try:
            if PROVIDER_PARAM not in row_l:
                raise HTTPException(status_code=422, detail=f"consulta-bl no trae la columna {PROVIDER_PARAM}")
            send = providers.get(provider)
            if send is None:
                raise HTTPException(status_code=422, detail=(
                    f"{PROVIDER_PARAM} vacío" if not provider
                    else f"Proveedor logístico sin integración: {provider[:60]}"))
            if not is_enabled(provider):
                # Proveedor apagado: no se envía ni se confirma; la fila sigue pendiente en consulta-bl.
                entry.update(status="skipped", detail="Proveedor deshabilitado (PROVEEDORES_DESHABILITADOS); queda pendiente")
                results.append(entry)
                continue
            sent = await send(row, booking)
        except _Rejected as rej:
            entry.update(rej.extra)
            _provider_error(entry, rej.exc)
            outcome = rej.outcome
            if outcome == "rejected":
                logger.warning("BL rechazado booking=%s proveedor=%s status=%s proveedor_status=%s",
                               booking, provider, rej.exc.status_code, rej.error.get("status"))
            elif outcome == "no_response":
                logger.warning("BL sin respuesta del proveedor booking=%s proveedor=%s status=%s "
                               "(pudo haberlo recibido: revisar antes de reintentar)", booking, provider,
                               rej.exc.status_code)
            else:
                logger.warning("BL no enviado booking=%s proveedor=%s status=%s detalle=%s", booking, provider,
                               rej.exc.status_code, rej.exc.detail)
            results.append(entry)
            # Se guarda la fila de origen, lo armado/enviado y lo que respondió el proveedor.
            rejected = {
                "booking": booking, "proveedor": provider, "source_row": row,
                ("prepared_bl" if outcome == "not_sent" else "sent_bl"): rej.body,
                "sent_at": datetime.now(ECUADOR_TZ).isoformat(timespec="seconds"),
                "action": outcome, "provider_error": rej.error,
            }
            if rej.calls is not None:
                rejected["bluepacific_calls"] = rej.calls
            rejected["result"] = {k: v for k, v in entry.items() if k != "booking"}
            snapshots.append(rejected)
            continue
        except HTTPException as exc:
            logger.warning("BL falló booking=%s proveedor=%s status=%s detalle=%s", booking, provider,
                           exc.status_code, exc.detail)
            _provider_error(entry, exc)
            results.append(entry)
            # Datos de la fila que impiden enviarla (sin proveedor, proveedor sin integración...): al respaldo.
            snapshots.append({"booking": booking, "proveedor": provider, "source_row": row,
                              "sent_at": datetime.now(ECUADOR_TZ).isoformat(timespec="seconds"),
                              "action": "not_sent", "provider_error": {"detail": str(exc.detail)},
                              "result": {k: v for k, v in entry.items() if k != "booking"}})
            continue
        except Exception:
            logger.exception("Error inesperado con el BL booking=%s proveedor=%s", booking, provider)
            entry.update(status="error", http_status=500, detail="Error interno")
            results.append(entry)
            continue

        entry.update(sent.extra)
        snap: dict[str, Any] = {"booking": booking, "proveedor": provider, "source_row": row,
                                "sent_bl": sent.body,
                                "sent_at": datetime.now(ECUADOR_TZ).isoformat(timespec="seconds"),
                                "action": sent.action, "provider_response": sent.response}
        if sent.calls is not None:
            snap["bluepacific_calls"] = sent.calls
        verb = "creado" if sent.action == "created" else "existente"
        # El proveedor aceptó el BL: se registra en Oracle.
        try:
            params = build_result_params(result_types, current_tstamp(), row, sent.response)
            snap["result_params"] = params
            written = await dbgateway_client.write([(result_slug, params)], _key(booking, params))
            entry.update(status="ok" if sent.action == "created" else "exists",
                         gateway_request_id=written["gateway_request_id"])
            logger.info("BL confirmado booking=%s proveedor=%s accion=%s slug=%s gateway_request_id=%s",
                        booking, provider, sent.action, result_slug, written["gateway_request_id"])
        except HTTPException as exc:
            logger.error("BL %s en %s pero NO registrado booking=%s status=%s", verb, provider, booking,
                         exc.status_code)
            entry.update(status="partial", http_status=exc.status_code,
                         detail=f"BL {verb} en {provider} pero NO registrado en Oracle: {exc.detail}")
        except Exception:
            logger.exception("BL %s en %s pero error inesperado al registrar booking=%s", verb, provider, booking)
            entry.update(status="partial", http_status=500,
                         detail=f"BL {verb} en {provider} pero NO registrado en Oracle: error interno")
        results.append(entry)
        snap["result"] = {k: v for k, v in entry.items() if k != "booking"}
        snapshots.append(snap)

    ok = sum(1 for r in results if r["status"] == "ok")
    exists = sum(1 for r in results if r["status"] == "exists")
    partial = sum(1 for r in results if r["status"] == "partial")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    by_provider: dict[str, int] = {}
    for r in results:
        by_provider[r.get("proveedor") or "(vacío)"] = by_provider.get(r.get("proveedor") or "(vacío)", 0) + 1
    summary: dict[str, Any] = {
        "source_slug": source_slug,
        "result_slug": result_slug,
        "source_rows": len(rows),
        "source_columns": sorted(rows[0]) if rows else [],
        "by_provider": by_provider,
        "total": len(results),
        "ok": ok,
        "exists": exists,
        "partial": partial,
        "skipped": skipped,
        "disabled_providers": sorted(settings.disabled_providers),
        "errors": len(results) - ok - exists - partial - skipped,
        "seconds": round(time.monotonic() - started, 1),
        "data_file": None,
        "results": results,
    }
    summary["data_file"] = save_execution(
        {"endpoint": "bl/sync-pending", "started_at": started_at.isoformat(timespec="seconds"),
         "finished_at": datetime.now(ECUADOR_TZ).isoformat(timespec="seconds"),
         **{k: summary[k] for k in ("source_slug", "result_slug", "source_rows", "by_provider", "total", "ok",
                                    "exists", "partial", "skipped", "errors")}},
        snapshots, started_at, subdir="ganz-bl", key="bls")
    logger.info("BL terminado total=%s por_proveedor=%s ok=%s ya_existian=%s parciales=%s omitidos=%s errores=%s "
                "segundos=%s", summary["total"], by_provider, ok, exists, partial, skipped, summary["errors"],
                summary["seconds"])
    return summary
