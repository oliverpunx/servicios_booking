"""Procesos de Blue Pacific.

A) Consulta y guardado (POST /api/v1/bluepacific/sync-pending), igual que GANZ:
   1. booking-pendientes (DBGW_PENDING_SLUG) con proveedor_logistico = BLUE PACIFIC -> bookings.
   2. Por cada booking: GET de Blue Pacific.
   3. get-booking (DBGW_EXISTS_SLUG) con proveedor_logistico = BLUE PACIFIC: ¿ya existe?
      - Sí -> update-booking (DBGW_UPDATE_SLUG), parámetros como en GANZ (fecha_etd <- etd, ...).
      - No -> get-shipment (DBGW_SHIPMENTS_SLUG, el mismo registro de GANZ); fecha_creacion = ahora.
   Los campos del GET de Blue Pacific se llaman igual que los de GANZ (etd, eta, ..., hbl,
   cod_containers), así que los tres slugs se llenan con la misma lógica que en GANZ.
   En los tres slugs se llenan también booking, tstamp, proveedor_logistico y columnas de la fila.

B) Envío del BL a Blue Pacific: lo ejecuta el proceso de BL (bl_sync, consulta-bl) para las filas
   con proveedor_logistico = BLUE PACIFIC. Aquí solo se arma el payload a partir de las columnas de
   consulta-bl (nombres de GANZ, ver BP_FIELD_MAP / BP_CONTAINER_MAP), se obtiene el HBL con el GET
   por booking y se hace el POST por HBL (éxito = status OK; dispara el correo del BL draft).

Mismo esquema que GANZ: un registro que falla no detiene a los demás; logs sin valores de campos;
respaldo JSON por ejecución (30 días); idempotencia en el DB Gateway.
"""
import hashlib
import json
import logging
import re
import time
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from .bluepacific_client import PATH_ID_RE, BluePacificError, bluepacific_client
from .bluepacific_schemas import BPUpdateIn
from .config import get_settings
from .dbgateway_client import dbgateway_client
from .ganz_snapshot import save_execution
from .json_tools import parse_containers
from .providers import disabled_summary, ensure_enabled, is_enabled
from .shipments_sync import BOOKING_RE, ECUADOR_TZ, PROVIDER_PARAM, build_params, current_tstamp, pending_params

logger = logging.getLogger("ganz_api")

def _json_or_none(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _bp_message(exc: BluePacificError) -> str | None:
    """Mensaje de Blue Pacific, recortado. Solo fuera de producción (puede contener datos)."""
    if get_settings().environment == "production":
        return None
    body = _json_or_none(exc.upstream_body)
    if isinstance(body, dict):
        text = " ".join(str(body.get(k)) for k in ("status", "code", "message", "error") if body.get(k))
    else:
        text = exc.upstream_body
    text = " ".join(str(text).split())[:300]
    return text or None


def _error_entry(entry: dict[str, Any], exc: HTTPException) -> dict[str, Any]:
    entry.update(status="error", http_status=exc.status_code, detail=str(exc.detail))
    if isinstance(exc, BluePacificError):
        entry["bp_status"] = exc.upstream_status
        message = _bp_message(exc)
        if message:
            entry["bp_message"] = message
    return entry


def _key(prefix: str, ident: str, params: dict[str, Any]) -> str:
    digest = hashlib.sha256(json.dumps({"id": ident, "params": params}, sort_keys=True,
                                       ensure_ascii=False, default=str).encode()).hexdigest()
    return f"{prefix}-{digest[:48]}"


# ----------------------------------------------------------------- A) consulta y guardado

def _pending_bookings(rows: list[dict[str, Any]], column: str) -> list[tuple[str, dict[str, Any]]]:
    if not rows:
        return []
    keys = {str(k).lower(): k for k in rows[0]}
    key = keys.get(column.lower()) or (next(iter(keys.values())) if len(keys) == 1 else None)
    if key is None:
        raise HTTPException(status_code=500, detail=(
            f"La consulta de pendientes no trae la columna {column} (DBGW_PENDING_BOOKING_COLUMN)"))
    items: dict[str, tuple[str, dict[str, Any]]] = {}
    for row in rows:
        value = row.get(key)
        if value is not None and str(value).strip():
            items.setdefault(json.dumps(row, sort_keys=True, default=str), (str(value).strip(), row))
    return list(items.values())


async def save_booking(booking: str, context: dict[str, Any] | None = None,
                       trace: dict[str, Any] | None = None) -> dict[str, Any]:
    """GET Blue Pacific -> get-booking -> update-booking (existe) o get-shipment (nuevo), como GANZ."""
    settings = get_settings()
    ensure_enabled(settings.bp_proveedor_logistico)
    dbgateway_client.ensure_configured()
    exists_slug, update_slug, insert_slug = (
        settings.dbgw_exists_slug, settings.dbgw_update_slug, settings.dbgw_shipments_slug)
    provider = {PROVIDER_PARAM: settings.bp_proveedor_logistico}  # BLUE PACIFIC

    order = await bluepacific_client.get_order(booking)
    if trace is not None:
        trace["read_at"] = datetime.now(ECUADOR_TZ).isoformat(timespec="seconds")
        trace["bp_response"] = order
    tstamp = current_tstamp()

    check_params = build_params(order, booking, await dbgateway_client.get_param_types(exists_slug),
                                tstamp, context, provider)
    found = await dbgateway_client.exists(exists_slug, check_params)
    slug = update_slug if found else insert_slug
    # Al registrar (booking nuevo), fecha_creacion = fecha y hora actual, como en GANZ.
    overrides = provider if found else {**provider, "fecha_creacion": tstamp}
    params = build_params(order, booking, await dbgateway_client.get_param_types(slug),
                          tstamp, context, overrides)
    action = "update" if found else "insert"
    if trace is not None:
        trace["checks"] = [{"check_slug": exists_slug, "check_params": check_params, "exists": found,
                            "action": action, "write_slug": slug}]
        trace["sent_params"] = params
    written = await dbgateway_client.write([(slug, params)], _key("bp-get", booking, {"slug": slug, **params}))
    logger.info("Blue Pacific %s booking=%s slug=%s gateway_request_id=%s",
                action, booking, slug, written["gateway_request_id"])
    return {"booking": booking, "hbl": order.get("hbl"), "action": action, "write_slug": slug,
            "gateway_request_id": written["gateway_request_id"]}


async def sync_pending_bookings() -> dict[str, Any]:
    settings = get_settings()
    if not is_enabled(settings.bp_proveedor_logistico):
        logger.warning("Blue Pacific consulta omitida: proveedor %s deshabilitado", settings.bp_proveedor_logistico)
        return disabled_summary(settings.bp_proveedor_logistico, pending_slug=settings.dbgw_pending_slug)
    bluepacific_client.ensure_configured()
    dbgateway_client.ensure_configured()
    pending_slug = settings.dbgw_pending_slug
    started, started_at = time.monotonic(), datetime.now(ECUADOR_TZ)

    read_params = await pending_params(pending_slug, settings.bp_proveedor_logistico)
    rows = await dbgateway_client.read_all(pending_slug, params=read_params, max_rows=settings.sync_max_bookings)
    items = _pending_bookings(rows, settings.dbgw_pending_booking_column)
    logger.info("Blue Pacific pendientes leídos slug=%s filas=%s bookings=%s", pending_slug, len(rows), len(items))

    results: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    for booking, row in items:
        entry: dict[str, Any] = {"booking": booking[:40]}
        if not BOOKING_RE.fullmatch(booking):
            results.append({**entry, "status": "error", "http_status": 422, "detail": "Booking inválido"})
            continue
        trace: dict[str, Any] = {}
        try:
            out = await save_booking(booking, context=row, trace=trace)
            entry.update(status="ok", action=out["action"], hbl=out["hbl"],
                         gateway_request_id=out["gateway_request_id"])
        except HTTPException as exc:
            logger.warning("Blue Pacific consulta falló booking=%s status=%s", booking, exc.status_code)
            _error_entry(entry, exc)
        except Exception:
            logger.exception("Error inesperado Blue Pacific booking=%s", booking)
            entry.update(status="error", http_status=500, detail="Error interno")
        results.append(entry)
        if "bp_response" in trace:
            snapshots.append({"booking": booking, "pending_row": row, **trace,
                              "result": {k: v for k, v in entry.items() if k != "booking"}})

    ok = sum(1 for r in results if r["status"] == "ok")
    summary: dict[str, Any] = {
        "pending_slug": pending_slug, "pending_params": read_params,
        "exists_slug": settings.dbgw_exists_slug, "update_slug": settings.dbgw_update_slug,
        "write_slug": settings.dbgw_shipments_slug,
        "pending_rows": len(rows), "pending_columns": sorted(rows[0]) if rows else [],
        "total": len(results), "ok": ok, "errors": len(results) - ok,
        "seconds": round(time.monotonic() - started, 1), "data_file": None, "results": results,
    }
    summary["data_file"] = save_execution(
        {"endpoint": "bluepacific/sync-pending", "started_at": started_at.isoformat(timespec="seconds"),
         "finished_at": datetime.now(ECUADOR_TZ).isoformat(timespec="seconds"),
         **{k: summary[k] for k in ("pending_slug", "pending_params", "exists_slug", "update_slug",
                                     "write_slug", "pending_rows", "total", "ok", "errors")}},
        snapshots, started_at, subdir="bluepacific", key="bookings")
    logger.info("Blue Pacific consulta terminada total=%s ok=%s errores=%s", summary["total"], ok, summary["errors"])
    return summary


# ----------------------------------------------------------------- B) envío del BL (desde consulta-bl)

# Campo de Blue Pacific <- columna de consulta-bl (mismos nombres que el BL de GANZ).
BP_FIELD_MAP: dict[str, str] = {
    "Booking": "booking",
    "DestinoFinal": "destination",
    "DescripcionPagoFlete": "payment_type",
    "DAE": "dae",
    "DireccionExportador": "info_shipper",
    "DireccionConsignatario": "info_consignee",
    "DireccionNotificador": "info_notify",
    "NumeroFactura": "numero_factura",
    "Temperatura": "temperatura",
}
# Campo de cada contenedor de Blue Pacific <- campo del contenedor en `containers` (JSON de consulta-bl).
BP_CONTAINER_MAP: dict[str, str] = {
    "NumeroContenedor": "cod_container",
    "PesoBruto": "peso_bruto",
    "PesoNeto": "peso_neto",
    "Bultos": "num_bultos",
    "TipoEmbalaje": "tipo_empaque",
    "Sello": "sellos",
    "Descripcion": "descripcion_adicional",
    "MarcasNumeros": "marcas",
}
CONTAINER_INT_FIELDS = frozenset({"Bultos"})
CONTAINER_NUM_FIELDS = frozenset({"PesoBruto", "PesoNeto"})
# Columnas que consulta-bl debe traer para Blue Pacific (el valor puede ser NULL): campo de Blue Pacific
# y su columna con nombre de GANZ; basta con cualquiera de las dos.
BP_REQUIRED_COLUMNS: tuple[str, ...] = ("Booking", "NumeroFactura", "Temperatura")


def _to_number(value: Any, as_int: bool) -> Any:
    """'1234,50' -> 1234.5; '2' o '2,0' -> 2 en enteros. Si no se puede, se deja igual (la validación avisa)."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if text == "":
        return None
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    try:
        number = float(text)
    except ValueError:
        return value
    if as_int:
        return int(number) if number.is_integer() else value
    return number


def _validation_detail(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:10]:
        parts.append(f"{'.'.join(str(x) for x in err.get('loc', ()))}: {err.get('msg', 'inválido')}")
    return "; ".join(parts)


def _text(value: Any) -> Any:
    return value if value is None or isinstance(value, str) else str(value)


# Campos de GANZ que Blue Pacific no usa: si en el JSON de containers vienen sin valor ("num_paquetes": ,)
# el texto no es JSON válido; para Blue Pacific se toman como null (y se ignoran). Solo estos dos campos.
_BP_IGNORED_EMPTY = re.compile(r'("(?:num_paquetes|measurement)"\s*:\s*)(?=[,}\]])', re.IGNORECASE)


def _parse_bp_containers(text: str) -> Any:
    """Como parse_containers, y además ignora num_paquetes/measurement vacíos (Blue Pacific no los usa).
    Si sigue sin ser JSON válido: 422 con el motivo, la posición y el campo (sin valores)."""
    label = "containers / ListaContenedores"
    repaired, n = _BP_IGNORED_EMPTY.subn(r"\1null", text)
    if not n:
        return parse_containers(text, label)
    try:
        return parse_containers(text, label)
    except HTTPException:
        value = parse_containers(repaired, label)  # error, si persiste, sobre el texto ya sin esos vacíos
        logger.info("containers con num_paquetes/measurement vacíos: se ignoran para Blue Pacific")
        return value


def _pick(values: dict[str, Any], bp_field: str, ganz_name: str) -> Any:
    """Valor por nombre de Blue Pacific (si viene con valor) o, si no, por nombre de GANZ.
    `values` tiene las claves en minúsculas."""
    value = values.get(bp_field.lower())
    return value if value is not None else values.get(ganz_name)


def build_bp_bl(row: dict[str, Any]) -> BPUpdateIn:
    """Payload de Blue Pacific a partir de una fila de consulta-bl.

    Acepta los dos formatos, en la cabecera y en cada contenedor: nombres de Blue Pacific (NumeroContenedor,
    PesoBruto, DireccionExportador, ...) o nombres de GANZ (cod_container, peso_bruto, info_shipper, ...).
    Si vienen ambos, gana el de Blue Pacific cuando tiene valor. Sin distinguir mayúsculas.
    """
    lowered = {str(k).lower(): v for k, v in row.items()}
    missing = [f"{f} / {BP_FIELD_MAP[f]}" for f in BP_REQUIRED_COLUMNS
               if f.lower() not in lowered and BP_FIELD_MAP[f] not in lowered]
    if missing:
        raise HTTPException(status_code=422, detail=(
            f"consulta-bl no trae las columnas requeridas por Blue Pacific: {', '.join(missing)}"))

    containers = _pick(lowered, "ListaContenedores", "containers")
    if containers is None or (isinstance(containers, str) and not containers.strip()):
        containers = []
    elif isinstance(containers, str):
        containers = _parse_bp_containers(containers)
    if isinstance(containers, dict):
        containers = [containers]
    if not isinstance(containers, list):
        raise HTTPException(status_code=422, detail="containers / ListaContenedores debe ser una lista JSON")

    lista: list[Any] = []
    for item in containers:
        if not isinstance(item, dict):
            lista.append(item)  # la validación lo reporta
            continue
        item_l = {str(k).lower(): v for k, v in item.items()}
        out: dict[str, Any] = {}
        for bp_field, source in BP_CONTAINER_MAP.items():
            value = _pick(item_l, bp_field, source)
            if bp_field in CONTAINER_INT_FIELDS or bp_field in CONTAINER_NUM_FIELDS:
                value = _to_number(value, bp_field in CONTAINER_INT_FIELDS)
            else:
                value = _text(value)
                if bp_field == "NumeroContenedor" and isinstance(value, str):
                    value = value.strip()  # " CGMU6578350" -> "CGMU6578350"
            out[bp_field] = value
        lista.append(out)

    data: dict[str, Any] = {}
    for bp_field, source in BP_FIELD_MAP.items():
        value = _pick(lowered, bp_field, source)
        data[bp_field] = _to_number(value, as_int=False) if bp_field == "Temperatura" else _text(value)
    if isinstance(data["Booking"], str):
        data["Booking"] = data["Booking"].strip()
    data["ListaContenedores"] = lista
    try:
        return BPUpdateIn.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=f"Datos del BL para Blue Pacific inválidos: {_validation_detail(exc)}")


async def get_hbl(booking: str, trace: list[dict[str, Any]] | None = None) -> str:
    """HBL de la orden, con el GET por booking. Sin HBL no se envía nada."""
    order = await bluepacific_client.get_order(booking, trace=trace)
    hbl = str(order.get("hbl") or "").strip()
    if not hbl:
        raise HTTPException(status_code=409, detail="La orden no tiene HBL en Blue Pacific; no se envía")
    if not PATH_ID_RE.fullmatch(hbl):
        raise HTTPException(status_code=502, detail="Blue Pacific devolvió un HBL con formato no válido")
    return hbl
