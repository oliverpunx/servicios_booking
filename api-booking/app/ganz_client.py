import asyncio
import logging
import time
from typing import Any

import httpx
from fastapi import HTTPException, status

from .config import get_settings
from .providers import ensure_enabled
from .tls import ssl_context

logger = logging.getLogger("ganz_api")


class GanzError(HTTPException):
    """Error devuelto por GANZ. Conserva su código y cuerpo SOLO para uso interno
    (p. ej. detectar 'BL ya existe'); al cliente de la API nunca se le devuelve el cuerpo."""

    def __init__(self, status_code: int, detail: str, upstream_status: int, upstream_body: str) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.upstream_status = upstream_status
        self.upstream_body = upstream_body[:2000]

class GanzClient:
    def __init__(self) -> None:
        self.settings = get_settings()
        self._token: str | None = None
        self._token_expires_at = 0.0
        self._token_lock = asyncio.Lock()
        # True cuando GANZ rechazó (401) el GANZ_API_KEY configurado.
        self._static_key_rejected = False

    @property
    def auth_mode(self) -> str:
        if self.settings.ganz_login_per_request:
            return "login_per_request"
        if self.settings.has_ganz_api_key and not self._static_key_rejected:
            return "api_key"
        return "credentials"

    def _debug_body(self, response: httpx.Response) -> str:
        # Solo fuera de producción: muestra el cuerpo del error de GANZ para diagnóstico.
        if self.settings.environment == "production":
            return ""
        body = response.text[:500].replace("\n", " ")
        return f" body={body}"

    async def _request(self, method: str, path: str, *, token: str | None = None,
                       params: dict[str, str] | None = None,
                       json_body: dict[str, Any] | None = None) -> Any:
        # Proveedor deshabilitado: ninguna llamada sale a GANZ (tampoco el login).
        ensure_enabled(self.settings.ganz_proveedor_logistico)
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        timeout = httpx.Timeout(self.settings.request_timeout_seconds)
        try:
            async with httpx.AsyncClient(timeout=timeout, verify=ssl_context(), follow_redirects=False) as client:
                response = await client.request(
                    method,
                    path if path.startswith(("http://", "https://"))
                    else f"{self.settings.ganz_base_url.rstrip('/')}/{path.lstrip('/')}",
                    headers=headers, params=params, json=json_body
                )
        except httpx.TimeoutException:
            logger.warning("GANZ timeout method=%s path=%s", method, path)
            raise HTTPException(status_code=504, detail="El servicio GANZ agotó el tiempo de espera")
        except httpx.RequestError:
            logger.exception("Error de conexión con GANZ method=%s path=%s", method, path)
            raise HTTPException(status_code=502, detail="No fue posible conectar con GANZ")

        if response.status_code >= 500:
            logger.error("GANZ devolvió error de servidor status=%s path=%s%s",
                         response.status_code, path, self._debug_body(response))
            raise GanzError(502, "GANZ no pudo procesar la solicitud", response.status_code, response.text)
        try:
            payload = response.json() if response.content else {}
        except ValueError:
            payload = {"message": "Respuesta no JSON recibida desde GANZ"}

        if response.is_error:
            # No devolver cuerpos de error de terceros: podrían contener datos sensibles.
            mapped = 400 if response.status_code in (400, 409, 422) else (
                403 if response.status_code == 403 else
                401 if response.status_code == 401 else 502
            )
            logger.warning("GANZ rechazó solicitud status=%s path=%s%s",
                           response.status_code, path, self._debug_body(response))
            raise GanzError(mapped, "GANZ rechazó la solicitud", response.status_code, response.text)
        return payload

    async def get_token(self, force_refresh: bool = False) -> str:
        async with self._token_lock:
            if not force_refresh and self._token and time.time() < self._token_expires_at:
                return self._token

            static_key = self.settings.ganz_api_key.get_secret_value()
            if static_key and not self._static_key_rejected:
                if not force_refresh:
                    return static_key
                # GANZ rechazó la clave configurada (401).
                if not self.settings.has_ganz_credentials:
                    logger.error("GANZ rechazó GANZ_API_KEY y no hay credenciales de respaldo")
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="El GANZ_API_KEY configurado es inválido o expiró; actualícelo y reinicie la API",
                    )
                logger.warning("GANZ rechazó GANZ_API_KEY; se usarán GANZ_EMAIL/GANZ_PASSWORD")
                self._static_key_rejected = True

            if not self.settings.has_ganz_credentials:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="No hay credenciales de GANZ configuradas",
                )

            token = await self.login()
            # El PDF indica 15 días; renovamos antes, tras 14 días.
            self._token = token
            self._token_expires_at = time.time() + 14 * 24 * 60 * 60
            return token

    async def login(self) -> str:
        """Hace POST /auth con GANZ_EMAIL/GANZ_PASSWORD y devuelve un token nuevo."""
        if not self.settings.has_ganz_credentials:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No hay credenciales de GANZ configuradas",
            )
        payload = await self._request(
            "POST", "/auth",
            json_body={
                "email": self.settings.ganz_email,
                "password": self.settings.ganz_password.get_secret_value()
            }
        )
        token = payload.get("access_token") if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token:
            logger.error("La respuesta de autenticación GANZ no contiene access_token")
            raise HTTPException(status_code=502, detail="Respuesta de autenticación inválida de GANZ")
        logger.info("Token GANZ obtenido; valor omitido deliberadamente del log")
        return token

    async def call(self, method: str, path: str, *, params=None, json_body=None) -> Any:
        if self.settings.ganz_login_per_request:
            # Login nuevo en cada solicitud; el token solo vive en esta llamada.
            token = await self.login()
            return await self._request(method, path, token=token, params=params, json_body=json_body)

        token = await self.get_token()
        try:
            return await self._request(method, path, token=token, params=params, json_body=json_body)
        except HTTPException as exc:
            if exc.status_code == 401:
                token = await self.get_token(force_refresh=True)
                return await self._request(method, path, token=token, params=params, json_body=json_body)
            raise

ganz_client = GanzClient()
