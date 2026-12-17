"""Proceso: GANZ GET /shipment -> tabla Oracle AQUA_EXPORT_GET_SHIPMENTS vía DB Gateway."""
import hashlib
import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status

from .config import get_settings
from .dbgateway_client import MAX_OPERATIONS_PER_TRANSACTION, dbgateway_client
from .ganz_client import ganz_client
from .ganz_snapshot import save_execution
from .providers import disabled_summary, ensure_enabled, is_enabled

logger = logging.getLogger("ganz_api")

# Columnas de AQUA_EXPORT_GET_SHIPMENTS = parámetros de la consulta del DB Gateway.
SHIPMENT_FIELDS: tuple[str, ...] = (
    "fecha_etd", "fecha_eta", "fecha_ata", "fecha_atd",
    "port_of_discharge_name", "cod_discharge_port",
    "port_of_load_name", "cod_load_port",
    "city_of_discharge", "code_city_of_discharge",
    "agent_name", "cod_agent",
    "vessel", "voyage", "hbl", "cod_containers",
)
BOOKING_RE = re.compile(r"[A-Za-z0-9_-]{3,40}")
DATE_FIELDS = frozenset({"fecha_etd", "fecha_eta", "fecha_ata", "fecha_atd"})
# Columna -> nombre de la clave en `data` de GANZ cuando no coinciden.
GANZ_KEYS: dict[str, str] = {
    "fecha_etd": "etd",
    "fecha_eta": "eta",
    "fecha_ata": "ata",
    "fecha_atd": "atd",
}
# Parámetros adicionales que la consulta puede declarar y que el proceso sabe llenar.
EXTRA_PARAMS = frozenset({"booking", "tstamp"})
# Parámetro de booking-pendientes / get-booking que indica el proveedor (TRANSOCEANICA, BLUE PACIFIC).
PROVIDER_PARAM = "proveedor_logistico"
# Formatos con los que se graban en Oracle (equivalentes a DD/MM/YYYY y DD/MM/YYYY HH24:MI).
DATE_OUTPUT_FORMAT = "%d/%m/%Y"
TSTAMP_OUTPUT_FORMAT = "%d/%m/%Y %H:%M"
# Hora de Ecuador continental (UTC-5, sin horario de verano). Fijo para no depender de tzdata en Windows.
ECUADOR_TZ = timezone(timedelta(hours=-5), "America/Guayaquil")
MAX_TEXT_LENGTH = 4000
_DATE_FORMATS = ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y", "%d/%m/%Y %H:%M:%S",
                 "%d/%m/%Y %H:%M", "%d-%m-%Y", "%Y/%m/%d")


def _invalid(field: str, reason: str) -> HTTPException:
    # Solo el nombre del campo, nunca el valor recibido.
    logger.warning("Dato de GANZ inválido field=%s reason=%s", field, reason)
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                         detail=f"GANZ devolvió un valor inválido en '{field}' ({reason})")


def extract_records(payload: Any) -> list[dict[str, Any]]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, dict):
        records = [data]
    elif isinstance(data, list):
        records = [r for r in data if isinstance(r, dict)]
    else:
        records = []
    if not records:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="GANZ no devolvió datos para el booking")
    if len(records) > MAX_OPERATIONS_PER_TRANSACTION:
        raise HTTPException(status_code=422, detail="GANZ devolvió demasiados registros para un booking")
    return records


def _lookup(record: dict[str, Any], field: str) -> Any:
    """Busca el valor de la columna en el registro de GANZ (sin distinguir mayúsculas)."""
    key = GANZ_KEYS.get(field, field)
    if key in record:
        return record[key]
    lowered = {str(k).lower(): v for k, v in record.items()}
    return lowered.get(key.lower())


def _parse_date(field: str, value: Any) -> datetime | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if not isinstance(value, str) or len(value) > 40:
        raise _invalid(field, "fecha con formato no soportado")
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=None) if parsed.tzinfo is None else parsed
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise _invalid(field, "fecha con formato no soportado")


def _format_date(value: datetime | None) -> str | None:
    """Fechas de GANZ -> 'dd/mm/yyyy' (la hora, si viene, se descarta)."""
    if value is None:
        return None
    return value.strftime(DATE_OUTPUT_FORMAT)


def current_tstamp() -> str:
    """Fecha y hora de la sincronización en Ecuador -> 'dd/mm/yyyy hh24:mi'."""
    return datetime.now(ECUADOR_TZ).strftime(TSTAMP_OUTPUT_FORMAT)


def _to_text(field: str, value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        parts = []
        for item in value:
            if item is None:
                continue
            if isinstance(item, dict):
                parts.append(json.dumps(item, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
            else:
                parts.append(str(item).strip())
        text = ",".join(p for p in parts if p)
    elif isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    else:
        text = str(value).strip()
    if not text:
        return None
    if len(text) > MAX_TEXT_LENGTH:
        raise _invalid(field, f"supera {MAX_TEXT_LENGTH} caracteres")
    return text


_ISO_DATE_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?(Z|[+-]\d{2}:?\d{2})?")


# Columnas de booking-pendientes que se envían con hora (dd/mm/yyyy hh24:mi); el resto de fechas, dd/mm/yyyy.
CONTEXT_DATETIME_PARAMS = frozenset({"fecha_creacion"})


def _as_ddmmyyyy(value: Any, fmt: str = DATE_OUTPUT_FORMAT) -> str | None:
    """Si el valor es una fecha (objeto o texto ISO 8601), la devuelve con `fmt`; si no, None."""
    if isinstance(value, datetime):
        return value.strftime(fmt)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day).strftime(fmt)
    if isinstance(value, str) and _ISO_DATE_RE.fullmatch(value.strip()):
        try:
            return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).strftime(fmt)
        except ValueError:
            return None
    return None


def _coerce(name: str, value: Any, ptype: str | None) -> Any:
    """Ajusta un valor de la fila de pendientes al tipo que declara el slug de escritura.

    Toda fecha (p. ej. fecha_creacion = 2026-11-16T00:00:00) se envía como dd/mm/yyyy.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if ptype not in ("int", "number", "bool"):
        fmt = TSTAMP_OUTPUT_FORMAT if name.lower() in CONTEXT_DATETIME_PARAMS else DATE_OUTPUT_FORMAT
        as_date = _as_ddmmyyyy(value, fmt)
        if as_date is not None:
            return as_date
    try:
        if ptype == "int":
            return int(value)
        if ptype == "number":
            return float(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"El valor de '{name}' no es del tipo {ptype}")
    if ptype in (None, "string"):
        text = str(value).strip()
        if len(text) > MAX_TEXT_LENGTH:
            raise _invalid(name, f"supera {MAX_TEXT_LENGTH} caracteres")
        return text
    return value


def build_params(record: dict[str, Any], booking: str, param_types: dict[str, str] | None,
                 tstamp: str, context: dict[str, Any] | None = None,
                 overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Arma los parámetros de get-shipment-export para UN registro de GANZ.

    Origen de cada parámetro que declara el slug (sin distinguir mayúsculas):
    - campos del shipment de GANZ (fecha_etd, hbl, ...), booking y tstamp;
    - cualquier otro (p. ej. empresa): la columna con ese nombre en la fila de booking-pendientes.
    """
    known = {f: f for f in (*SHIPMENT_FIELDS, *EXTRA_PARAMS)}
    ctx = {str(k).lower(): v for k, v in (context or {}).items()}
    forced = {str(k).lower(): v for k, v in (overrides or {}).items()}
    params: dict[str, Any] = {}

    if param_types is None:
        # Sin descripción del slug: campos del shipment + tstamp + columnas de la fila pendiente.
        names = {f: None for f in (*SHIPMENT_FIELDS, "tstamp")}
        names.update({k: None for k in ctx if k not in names})
        names.update({k: None for k in forced if k not in names})
        param_types = names  # type: ignore[assignment]

    unsupported: list[str] = []
    for name, ptype in param_types.items():
        key = name.lower()
        field = known.get(key)
        if key in forced:
            params[name] = forced[key]
        elif field == "booking":
            params[name] = booking
        elif field == "tstamp":
            params[name] = tstamp
        elif field in DATE_FIELDS:
            params[name] = _format_date(_parse_date(field, _lookup(record, field)))
        elif field is not None:
            params[name] = _to_text(field, _lookup(record, field))
        elif key in ctx:
            params[name] = _coerce(name, ctx[key], ptype)
        else:
            unsupported.append(name)

    if unsupported:
        names_txt = ", ".join(sorted(unsupported))
        logger.error("get-shipment-export declara parámetros sin origen: %s", names_txt)
        raise HTTPException(
            status_code=500,
            detail=("La consulta de escritura pide parámetros que no vienen de GANZ ni de "
                    f"booking-pendientes ({names_txt})"),
        )
    return params


async def pending_params(slug: str, provider: str) -> dict[str, Any]:
    """Parámetros de booking-pendientes: proveedor_logistico (según el proveedor que se procesa)
    y empresa (valor fijo DBGW_PENDING_EMPRESA)."""
    empresa = get_settings().dbgw_pending_empresa
    types = await dbgateway_client.get_param_types(slug)
    if types is None:
        return {PROVIDER_PARAM: provider, **({"empresa": empresa} if empresa else {})}
    params: dict[str, Any] = {}
    unsupported: list[str] = []
    for name in types:
        if name.lower() == PROVIDER_PARAM:
            params[name] = provider
        elif name.lower() == "empresa":
            if not empresa:
                raise HTTPException(status_code=503, detail=(
                    "La consulta de pendientes pide 'empresa': configure DBGW_PENDING_EMPRESA en el .env"))
            params[name] = empresa
        else:
            unsupported.append(name)
    if unsupported:
        names = ", ".join(sorted(unsupported))
        logger.error("La consulta de pendientes declara parámetros no soportados: %s", names)
        raise HTTPException(status_code=500, detail=(
            f"La consulta de pendientes pide parámetros que la API no sabe llenar ({names})"))
    return params


def idempotency_key(booking: str, operations: list[tuple[str, dict[str, Any]]]) -> str:
    digest = hashlib.sha256(
        json.dumps({"booking": booking, "operations": operations}, sort_keys=True,
                   ensure_ascii=False, default=str).encode()
    ).hexdigest()
    return f"ganz-shipment-{digest[:48]}"


async def sync_shipment(booking: str, context: dict[str, Any] | None = None,
                        trace: dict[str, Any] | None = None) -> dict[str, Any]:
    """Un booking:

    1. API GANZ GET /shipment.
    2. Por cada registro de `data`: get-booking (lectura) para saber si ya existe.
    3. Si existe -> update-booking; si no -> get-shipment-export.

    Los parámetros de los tres slugs se llenan por nombre: datos de GANZ, booking, tstamp y
    columnas de la fila de booking-pendientes (`context`).
    `trace` (opcional) recibe lo leído y lo enviado, para el respaldo JSON.
    """
    dbgateway_client.ensure_configured()
    settings = get_settings()
    insert_slug, update_slug, exists_slug = (
        settings.dbgw_shipments_slug, settings.dbgw_update_slug, settings.dbgw_exists_slug)

    payload = await ganz_client.call("GET", "/shipment", params={"booking": booking})
    if trace is not None:
        trace["read_at"] = datetime.now(ECUADOR_TZ).isoformat(timespec="seconds")
        trace["ganz_response"] = payload
    records = extract_records(payload)

    exists_types = await dbgateway_client.get_param_types(exists_slug)
    types_by_slug = {
        insert_slug: await dbgateway_client.get_param_types(insert_slug),
        update_slug: await dbgateway_client.get_param_types(update_slug),
    }
    tstamp = current_tstamp()  # el mismo para todos los registros de esta sincronización
    provider = {PROVIDER_PARAM: settings.ganz_proveedor_logistico}  # TRANSOCEANICA

    operations: list[tuple[str, dict[str, Any]]] = []
    checks: list[dict[str, Any]] = []
    for record in records:
        check_params = build_params(record, booking, exists_types, tstamp, context, provider)
        found = await dbgateway_client.exists(exists_slug, check_params)
        slug = update_slug if found else insert_slug
        # Al registrar (booking nuevo), fecha_creacion = fecha y hora actual, como tstamp.
        overrides = provider if found else {**provider, "fecha_creacion": tstamp}
        operations.append((slug, build_params(record, booking, types_by_slug[slug], tstamp, context, overrides)))
        checks.append({"check_slug": exists_slug, "check_params": check_params, "exists": found,
                       "action": "update" if found else "insert", "write_slug": slug})
        if trace is not None:
            trace["checks"] = checks
            trace["sent_params"] = [params for _, params in operations]

    actions = sorted({c["action"] for c in checks})
    action = actions[0] if len(actions) == 1 else "mixed"
    result = await dbgateway_client.write(operations, idempotency_key(booking, operations))
    logger.info("Shipment %s booking=%s registros=%s slugs=%s gateway_request_id=%s",
                action, booking, len(operations), sorted({s for s, _ in operations}),
                result["gateway_request_id"])
    return {
        "booking": booking,
        "action": action,
        "records": len(operations),
        "affected_rows": result["affected_rows"],
        "gateway_request_id": result["gateway_request_id"],
        "message": {"update": f"Booking actualizado con {update_slug}",
                    "insert": f"Booking registrado con {insert_slug}"}.get(action,
                                                                        "Registros actualizados y registrados"),
    }


def _pending_items(rows: list[dict[str, Any]], column: str) -> list[tuple[str, dict[str, Any]]]:
    """[(booking, fila)] de booking-pendientes, en orden, sin filas idénticas repetidas.

    Un mismo booking con distinta empresa (u otra columna distinta) se procesa una vez por fila.
    """
    if not rows:
        return []
    keys = {str(k).lower(): k for k in rows[0]}
    key = keys.get(column.lower())
    if key is None and len(keys) == 1:
        key = next(iter(keys.values()))  # una sola columna: se usa esa
    if key is None:
        logger.error("booking-pendientes no trae la columna %s; columnas=%s", column, sorted(keys))
        raise HTTPException(status_code=500,
                            detail=f"La consulta de pendientes no trae la columna {column} (DBGW_PENDING_BOOKING_COLUMN)")
    items: dict[str, tuple[str, dict[str, Any]]] = {}
    for row in rows:
        value = row.get(key)
        if value is not None and str(value).strip():
            signature = json.dumps(row, sort_keys=True, default=str)
            items.setdefault(signature, (str(value).strip(), row))
    return list(items.values())


async def sync_pending() -> dict[str, Any]:
    """Proceso completo:

    1. booking-pendientes (sin parámetros) -> TODOS los bookings pendientes.
    2. Por cada booking: API GANZ GET /shipment.
    3. Por cada booking: get-shipment-export con los datos de GANZ + los de su fila pendiente.

    Un booking que falla no detiene a los demás.
    """
    settings = get_settings()
    if not is_enabled(settings.ganz_proveedor_logistico):
        logger.warning("Sync de pendientes omitido: proveedor %s deshabilitado", settings.ganz_proveedor_logistico)
        return disabled_summary(settings.ganz_proveedor_logistico, pending_slug=settings.dbgw_pending_slug)
    dbgateway_client.ensure_configured()
    started = time.monotonic()
    started_at = datetime.now(ECUADOR_TZ)
    snapshots: list[dict[str, Any]] = []

    read_params = await pending_params(settings.dbgw_pending_slug, settings.ganz_proveedor_logistico)
    rows = await dbgateway_client.read_all(settings.dbgw_pending_slug, params=read_params,
                                           max_rows=settings.sync_max_bookings)
    items = _pending_items(rows, settings.dbgw_pending_booking_column)
    logger.info("Pendientes leídos slug=%s filas=%s bookings=%s columnas=%s", settings.dbgw_pending_slug,
                len(rows), len(items), sorted(rows[0]) if rows else [])

    results: list[dict[str, Any]] = []
    for booking, row in items:
        if not BOOKING_RE.fullmatch(booking):
            logger.warning("Booking pendiente con formato inválido; se omite")
            results.append({"booking": booking[:40], "status": "error", "http_status": 422,
                            "detail": "Booking inválido"})
            continue
        trace: dict[str, Any] = {}
        try:
            outcome = await sync_shipment(booking, context=row, trace=trace)
            results.append({"booking": booking, "status": "ok", "action": outcome["action"],
                            "records": outcome["records"],
                            "gateway_request_id": outcome["gateway_request_id"]})
        except HTTPException as exc:
            logger.warning("Sync falló booking=%s status=%s", booking, exc.status_code)
            results.append({"booking": booking, "status": "error", "http_status": exc.status_code,
                            "detail": str(exc.detail)})
        except Exception:
            logger.exception("Error inesperado en sync booking=%s", booking)
            results.append({"booking": booking, "status": "error", "http_status": 500,
                            "detail": "Error interno"})
        if "ganz_response" in trace:  # solo lecturas correctas de GANZ
            snapshots.append({"booking": booking, "pending_row": row, **trace,
                              "result": {k: v for k, v in results[-1].items() if k != "booking"}})

    ok = sum(1 for r in results if r["status"] == "ok")
    summary = {
        "pending_slug": settings.dbgw_pending_slug,
        "pending_params": read_params,
        "exists_slug": settings.dbgw_exists_slug,
        "update_slug": settings.dbgw_update_slug,
        "write_slug": settings.dbgw_shipments_slug,
        "pending_rows": len(rows),
        "pending_columns": sorted(rows[0]) if rows else [],
        "total": len(results),
        "ok": ok,
        "errors": len(results) - ok,
        "seconds": round(time.monotonic() - started, 1),
        "data_file": None,
        "results": results,
    }
    summary["data_file"] = save_execution(
        {"endpoint": "sync-pending", "started_at": started_at.isoformat(timespec="seconds"),
         "finished_at": datetime.now(ECUADOR_TZ).isoformat(timespec="seconds"),
         **{k: summary[k] for k in ("pending_slug", "exists_slug", "update_slug", "write_slug",
                                     "pending_rows", "total", "ok", "errors")}},
        snapshots, started_at)
    logger.info("Sync de pendientes terminado total=%s ok=%s errores=%s segundos=%s",
                summary["total"], ok, summary["errors"], summary["seconds"])
    return summary


async def sync_single(booking: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """/sync de un booking, con respaldo JSON si GANZ respondió correctamente."""
    ensure_enabled(get_settings().ganz_proveedor_logistico)
    started_at = datetime.now(ECUADOR_TZ)
    trace: dict[str, Any] = {}
    outcome: dict[str, Any] | None = None
    error: HTTPException | None = None
    try:
        outcome = await sync_shipment(booking, context=context, trace=trace)
        result = {"status": "ok", "action": outcome["action"], "records": outcome["records"],
                  "gateway_request_id": outcome["gateway_request_id"]}
    except HTTPException as exc:
        error = exc
        result = {"status": "error", "http_status": exc.status_code, "detail": str(exc.detail)}
    data_file = None
    if "ganz_response" in trace:
        data_file = save_execution(
            {"endpoint": "sync", "started_at": started_at.isoformat(timespec="seconds"),
             "finished_at": datetime.now(ECUADOR_TZ).isoformat(timespec="seconds"),
             "exists_slug": get_settings().dbgw_exists_slug,
             "update_slug": get_settings().dbgw_update_slug,
             "write_slug": get_settings().dbgw_shipments_slug},
            [{"booking": booking, "pending_row": context, **trace, "result": result}], started_at)
    if error is not None:
        raise error
    return {**outcome, "data_file": data_file}
