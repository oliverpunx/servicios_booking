"""Cliente de la integración externa de órdenes de Blue Pacific (logihub).

Ver api-pacific-documentacion.pdf:
- GET  {BP_BASE_URL}/public/integrations/orders/{booking} -> datos del embarque (200) o 404 sin cuerpo.
- POST {BP_BASE_URL}/public/integrations/orders/{hbl}     -> actualiza la orden FCL; 200 {"status":"OK"}.
- Authorization: Bearer {BP_TOKEN} (token fijo del Space; solo en el .env, nunca en logs ni respuestas).

Mismos controles que el cliente de GANZ: TLS verificado, sin redirecciones, timeout, identificadores
validados antes de ir en la URL, y errores del proveedor resumidos para el cliente de la API.

Registro de intercambios: si se pasa `trace` (lista), cada llamada agrega lo que se envió exactamente
(método, URL, cuerpo tal cual salió) y lo que respondió Blue Pacific (código HTTP y cuerpo tal cual
llegó). El token nunca se registra. Lo usa el respaldo JSON del proceso de BL (data/ganz-bl).
"""
import json
import logging
import re
import time
from datetime import datetime
from typing import Any

import httpx
from fastapi import HTTPException, status

from .config import get_settings
from .providers import ensure_enabled
from .tls import ssl_context

logger = logging.getLogger("ganz_api")

ORDERS_PATH = "/public/integrations/orders"
# Identificadores que van en la ruta (booking o HBL): sin '/', '?', '#', '..' ni espacios.
PATH_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,60}")
# Tamaño máximo del cuerpo de respuesta que se guarda en el registro.
TRACE_MAX_BODY = 200_000


def _parsed(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


class BluePacificError(HTTPException):
    """Error devuelto por Blue Pacific. Conserva su código y cuerpo SOLO para uso interno."""

    def __init__(self, status_code: int, detail: str, upstream_status: int, upstream_body: str) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.upstream_status = upstream_status
        self.upstream_body = upstream_body[:2000]


class BluePacificClient:
    def __init__(self) -> None:
        self.settings = get_settings()

    def ensure_configured(self) -> None:
        if not self.settings.bp_token.get_secret_value():
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                                detail="Blue Pacific no configurado: defina BP_TOKEN")

    def _debug_body(self, response: httpx.Response) -> str:
        if self.settings.environment == "production":
            return ""
        return " body=" + response.text[:500].replace("\n", " ")

    def _url(self, identifier: str) -> str:
        if not PATH_ID_RE.fullmatch(identifier):
            raise HTTPException(status_code=422, detail="Identificador inválido para Blue Pacific")
        return f"{self.settings.bp_base_url.rstrip('/')}{ORDERS_PATH}/{identifier}"

    async def _request(self, method: str, identifier: str, json_body: dict[str, Any] | None = None,
                       trace: list[dict[str, Any]] | None = None) -> httpx.Response:
        # Proveedor deshabilitado: ninguna llamada sale a Blue Pacific.
        ensure_enabled(self.settings.bp_proveedor_logistico)
        self.ensure_configured()
        url = self._url(identifier)
        headers = {"Accept": "application/json",
                   "Authorization": f"Bearer {self.settings.bp_token.get_secret_value()}"}
        content: bytes | None = None
        body_text: str | None = None
        if json_body is not None:
            # Se serializa aquí (mismo formato que httpx 0.28) para registrar exactamente lo que sale.
            body_text = json.dumps(json_body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            content = body_text.encode("utf-8")
            headers["Content-Type"] = "application/json"
        timeout = httpx.Timeout(self.settings.bp_timeout_seconds)
        path = f"{ORDERS_PATH}/{identifier}"
        record: dict[str, Any] | None = None
        if trace is not None:
            record = {"at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                      "method": method, "url": url,
                      "request_headers": {**{k: v for k, v in headers.items() if k != "Authorization"},
                                          "Authorization": "Bearer ***"},
                      "request_body": json_body, "request_body_raw": body_text}
            trace.append(record)
        started = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=timeout, verify=ssl_context(), follow_redirects=False) as client:
                response = await client.request(method, url, headers=headers, content=content)
        except httpx.TimeoutException:
            if record is not None:
                record.update(error="timeout", duration_ms=round((time.monotonic() - started) * 1000))
            logger.warning("Blue Pacific timeout method=%s path=%s", method, path)
            raise HTTPException(status_code=504, detail="Blue Pacific agotó el tiempo de espera")
        except httpx.RequestError as exc:
            if record is not None:
                record.update(error=f"conexión: {type(exc).__name__}",
                              duration_ms=round((time.monotonic() - started) * 1000))
            logger.exception("Error de conexión con Blue Pacific method=%s path=%s", method, path)
            raise HTTPException(status_code=502, detail="No fue posible conectar con Blue Pacific")
        if record is not None:
            text = response.text
            record.update(
                duration_ms=round((time.monotonic() - started) * 1000),
                status=response.status_code,
                response_headers={k: v for k, v in response.headers.items()
                                  if k.lower() in ("content-type", "content-length", "date")},
                response_body=_parsed(text),
                response_body_raw=text[:TRACE_MAX_BODY],
                response_body_truncated=len(text) > TRACE_MAX_BODY,
            )
        return response

    def _raise_for_error(self, method: str, identifier: str, response: httpx.Response) -> None:
        path = f"{ORDERS_PATH}/{identifier}"
        if response.status_code >= 500:
            logger.error("Blue Pacific devolvió error de servidor status=%s method=%s path=%s%s",
                         response.status_code, method, path, self._debug_body(response))
            raise BluePacificError(502, "Blue Pacific no pudo procesar la solicitud",
                                   response.status_code, response.text)
        if response.is_error:
            logger.warning("Blue Pacific rechazó solicitud status=%s method=%s path=%s%s",
                           response.status_code, method, path, self._debug_body(response))
            mapped = {400: 400, 401: 502, 403: 502, 404: 404, 409: 409, 422: 400}.get(response.status_code, 502)
            detail = ("Blue Pacific no reconoce el token (revise BP_TOKEN)" if response.status_code in (401, 403)
                      else "Blue Pacific rechazó la solicitud")
            raise BluePacificError(mapped, detail, response.status_code, response.text)

    async def get_order(self, booking: str, trace: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """GET por booking. 404 = sin embarque activo para ese booking."""
        response = await self._request("GET", booking, trace=trace)
        if response.status_code == 404:
            logger.info("Blue Pacific sin embarque activo booking=%s", booking)
            raise BluePacificError(404, "Blue Pacific no tiene un embarque activo para ese booking",
                                   404, response.text)
        self._raise_for_error("GET", booking, response)
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            logger.error("Blue Pacific respuesta GET no JSON booking=%s", booking)
            raise HTTPException(status_code=502, detail="Respuesta inválida de Blue Pacific")
        return payload

    async def update_order(self, hbl: str, body: dict[str, Any],
                           trace: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """POST por HBL. Éxito = HTTP 200 con {"status": "OK"}."""
        response = await self._request("POST", hbl, json_body=body, trace=trace)
        self._raise_for_error("POST", hbl, response)
        try:
            payload = response.json() if response.content else {}
        except ValueError:
            payload = {}
        if not isinstance(payload, dict) or str(payload.get("status", "")).upper() != "OK":
            logger.warning("Blue Pacific POST sin status OK hbl=%s http=%s%s",
                           hbl, response.status_code, self._debug_body(response))
            raise BluePacificError(502, "Blue Pacific no confirmó la actualización (status distinto de OK)",
                                   response.status_code, response.text)
        return payload


bluepacific_client = BluePacificClient()
