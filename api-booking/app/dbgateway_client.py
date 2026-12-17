"""Cliente del DB Gateway (ver Manual-DB-Gateway.pdf, sección 6).

- Autenticación con X-API-Key (secreto solo en servidor, nunca en logs).
- Solo se envían nombres de consulta (slug) y parámetros; nunca SQL.
- Escrituras con Idempotency-Key para que un reintento no duplique datos.
"""
import json
import logging
import re
from typing import Any

import httpx
from fastapi import HTTPException, status

from .config import get_settings
from .tls import ssl_context

logger = logging.getLogger("ganz_api")

MAX_OPERATIONS_PER_TRANSACTION = 50
_SAFE_CODE = re.compile(r"^[A-Z0-9_]{1,60}$")
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


class DBGatewayClient:
    def __init__(self) -> None:
        self.settings = get_settings()
        self._param_types_cache: dict[str, dict[str, str]] = {}

    def ensure_configured(self) -> None:
        if not self.settings.dbgw_api_key.get_secret_value() or not self.settings.dbgw_shipments_slug:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="DB Gateway no configurado: defina DBGW_API_KEY y DBGW_SHIPMENTS_SLUG",
            )

    async def _request(self, method: str, path: str, *, json_body: dict[str, Any] | None = None,
                       idempotency_key: str | None = None) -> tuple[dict[str, Any], str]:
        headers = {
            "Accept": "application/json",
            "X-API-Key": self.settings.dbgw_api_key.get_secret_value(),
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        url = f"{self.settings.dbgw_base_url.rstrip('/')}/client/{path.lstrip('/')}"
        timeout = httpx.Timeout(self.settings.dbgw_timeout_seconds)
        try:
            async with httpx.AsyncClient(timeout=timeout, verify=ssl_context(), follow_redirects=False) as client:
                response = await client.request(method, url, headers=headers, json=json_body)
        except httpx.TimeoutException:
            logger.warning("DB Gateway timeout method=%s path=%s", method, path)
            raise HTTPException(status_code=504, detail="El DB Gateway agotó el tiempo de espera")
        except httpx.RequestError:
            logger.exception("Error de conexión con DB Gateway method=%s path=%s", method, path)
            raise HTTPException(status_code=502, detail="No fue posible conectar con el DB Gateway")

        request_id = response.headers.get("X-Request-ID", "")
        request_id = request_id if _SAFE_REQUEST_ID.match(request_id) else ""
        try:
            envelope = response.json()
        except ValueError:
            envelope = None
        if not isinstance(envelope, dict):
            logger.error("DB Gateway respuesta no JSON status=%s path=%s request_id=%s",
                         response.status_code, path, request_id)
            raise HTTPException(status_code=502, detail="Respuesta inválida del DB Gateway")

        if response.is_error or envelope.get("success") is not True:
            error = envelope.get("error") if isinstance(envelope.get("error"), dict) else {}
            code = str(error.get("code") or "")
            code = code if _SAFE_CODE.match(code) else "UNKNOWN"
            # En production no se registran ni devuelven mensajes/detalles del gateway: podrían contener datos.
            # Fuera de production se muestran (recortados) para diagnosticar, p. ej. qué parámetro falta.
            message = self._debug_message(error)
            logger.warning("DB Gateway rechazó solicitud status=%s code=%s path=%s request_id=%s%s",
                           response.status_code, code, path, request_id,
                           f" mensaje={message}" if message else "")
            if response.status_code == 429:
                http_status = status.HTTP_503_SERVICE_UNAVAILABLE
            elif response.status_code == 409:
                http_status = status.HTTP_409_CONFLICT
            else:
                http_status = status.HTTP_502_BAD_GATEWAY
            raise HTTPException(
                status_code=http_status,
                detail=(f"DB Gateway rechazó la solicitud (código {code}, referencia {request_id or 'n/d'})"
                        + (f": {message}" if message else "")),
            )
        return envelope, request_id

    def _debug_message(self, error: dict[str, Any]) -> str | None:
        """Mensaje y detalles del error del gateway, en una línea y recortados. Solo fuera de production."""
        if self.settings.environment == "production":
            return None
        parts = []
        msg = error.get("message")
        if isinstance(msg, str) and msg.strip():
            parts.append(msg.strip())
        details = error.get("details")
        if details not in (None, "", [], {}):
            parts.append(details if isinstance(details, str)
                         else json.dumps(details, ensure_ascii=False, default=str))
        text = " ".join(" ".join(parts).split())[:300]
        return text or None

    async def get_param_types(self, slug: str) -> dict[str, str] | None:
        """Devuelve {parametro: tipo} declarados por la consulta, o None si no se pudo leer."""
        if slug in self._param_types_cache:
            return self._param_types_cache[slug]
        try:
            envelope, _ = await self._request("GET", f"/queries/{slug}")
        except HTTPException as exc:
            logger.warning("No se pudo describir la consulta slug=%s status=%s; se enviarán todos los campos",
                           slug, exc.status_code)
            return None
        data = envelope.get("data")
        params = data.get("params") if isinstance(data, dict) else None
        if not isinstance(params, list):
            logger.warning("La descripción de slug=%s no trae 'params'; se enviarán todos los campos", slug)
            return None
        types: dict[str, str] = {}
        for item in params:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                types[item["name"]] = str(item.get("type") or "string").lower()
        self._param_types_cache[slug] = types
        return types

    async def exists(self, slug: str, params: dict[str, Any]) -> bool:
        """Ejecuta una consulta de lectura; True si devuelve al menos una fila."""
        envelope, _ = await self._request(
            "POST", f"/queries/{slug}/run", json_body={"params": params, "page": 1, "page_size": 1})
        data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
        rows = data.get("rows") if isinstance(data.get("rows"), list) else []
        return len(rows) > 0

    async def write(self, operations: list[tuple[str, dict[str, Any]]], idempotency_key: str) -> dict[str, Any]:
        """Una operación: POST /queries/{slug}/run. Varias: POST /transactions (todo o nada).

        operations = [(slug, params), ...]; cada una puede usar un slug distinto.
        """
        if not operations:
            raise ValueError("operations vacío")
        if len(operations) > MAX_OPERATIONS_PER_TRANSACTION:
            raise HTTPException(status_code=422,
                                detail=f"Demasiados registros para una transacción (máx. {MAX_OPERATIONS_PER_TRANSACTION})")
        if len(operations) == 1:
            slug, params = operations[0]
            envelope, request_id = await self._request(
                "POST", f"/queries/{slug}/run", json_body={"params": params}, idempotency_key=idempotency_key)
        else:
            envelope, request_id = await self._request(
                "POST", "/transactions",
                json_body={"operations": [{"query": s, "params": p} for s, p in operations]},
                idempotency_key=idempotency_key)
        data = envelope.get("data")
        affected = data.get("affected_rows") if isinstance(data, dict) else None
        return {"affected_rows": affected if isinstance(affected, int) else None,
                "gateway_request_id": request_id or None}

    async def read_all(self, slug: str, *, params: dict[str, Any] | None = None,
                       page_size: int = 100, max_rows: int = 500) -> list[dict[str, Any]]:
        """Ejecuta una consulta de lectura y devuelve todas sus filas como dicts {columna: valor}.

        Recorre las páginas (meta.has_more) hasta max_rows; más filas que eso es un error,
        para no procesar parcialmente sin que nadie lo note.
        """
        rows_out: list[dict[str, Any]] = []
        page = 1
        max_pages = max_rows // page_size + 2
        while page <= max_pages:
            envelope, request_id = await self._request(
                "POST", f"/queries/{slug}/run",
                json_body={"params": params or {}, "page": page, "page_size": page_size})
            data = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
            columns = data.get("columns") if isinstance(data.get("columns"), list) else []
            rows = data.get("rows") if isinstance(data.get("rows"), list) else []
            for row in rows:
                if isinstance(row, dict):
                    rows_out.append(row)
                elif isinstance(row, list) and len(row) == len(columns):
                    rows_out.append({str(c): v for c, v in zip(columns, row)})
                else:
                    logger.error("Fila con formato inesperado slug=%s request_id=%s", slug, request_id)
                    raise HTTPException(status_code=502, detail="Respuesta inválida del DB Gateway")
            if len(rows_out) > max_rows:
                logger.error("Lectura excede el máximo slug=%s max_rows=%s", slug, max_rows)
                raise HTTPException(status_code=422,
                                    detail=f"La consulta {slug} devolvió más de {max_rows} filas (SYNC_MAX_BOOKINGS)")
            meta = envelope.get("meta") if isinstance(envelope.get("meta"), dict) else {}
            if meta.get("has_more") is not True or not rows:
                return rows_out
            page += 1
        raise HTTPException(status_code=502, detail="El DB Gateway devolvió demasiadas páginas")


dbgateway_client = DBGatewayClient()
