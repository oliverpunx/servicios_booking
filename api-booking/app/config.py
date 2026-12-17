import re
from functools import lru_cache
from urllib.parse import urlparse
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import SecretStr, field_validator, model_validator

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore",
                                      hide_input_in_errors=True)  # errores sin valores (secretos)

    app_name: str = "GANZ BL API"
    environment: str = "development"
    api_key: SecretStr  # mínimo 32 caracteres
    ganz_base_url: str = "https://ganz-back.transoceanica.com.ec/api/external"
    # URL completa del endpoint de GANZ para crear BL (POST).
    ganz_bl_url: str = "http://54.221.78.172:9001/api/external/bl"
    # Cómo responde GANZ en POST /bl cuando el BL ya existe. Vacíos = detección desactivada.
    # Si se configuran ambos, deben cumplirse los dos.
    ganz_bl_exists_status: int | None = None   # código HTTP, p. ej. 409
    ganz_bl_exists_text: str = ""              # texto o código de error en la respuesta, sin distinguir mayúsculas
    # Opción 1: token/API key de GANZ ya obtenido (POST /auth) y configurado aquí.
    ganz_api_key: SecretStr = SecretStr("")
    # Opción 2: credenciales para que la API obtenga y renueve el token sola.
    # Si se definen ambas opciones, GANZ_API_KEY se usa primero y las
    # credenciales sirven de respaldo cuando GANZ rechaza el token (401).
    ganz_email: str = ""
    ganz_password: SecretStr = SecretStr("")
    # True: cada solicitud hace POST /auth, obtiene un token nuevo y ejecuta la
    # operación con él (no se guarda ningún token). Requiere GANZ_EMAIL/GANZ_PASSWORD
    # y en este modo GANZ_API_KEY se ignora.
    # False: se usa GANZ_API_KEY o un token en caché renovado ante 401.
    ganz_login_per_request: bool = True
    request_timeout_seconds: float = 10.0
    cors_origins: str = ""
    trusted_hosts: str = "localhost,127.0.0.1"
    log_level: str = "INFO"
    # Archivo de log propio (relativo a la carpeta del proyecto o absoluto). Vacío = solo consola.
    log_file: str = "logs/api-ganz.log"
    log_max_bytes: int = 10 * 1024 * 1024   # tamaño máximo antes de rotar
    log_backup_count: int = 10              # archivos rotados que se conservan

    # DB Gateway (Manual-DB-Gateway.pdf). La API key empieza con ak_ y es secreta.
    dbgw_base_url: str = "https://bridge.aquagold.com.ec/db-gateway/api/v1"
    dbgw_api_key: SecretStr = SecretStr("")
    # Slug de la consulta de escritura (MERGE) sobre AQUA_EXPORT_GET_SHIPMENTS.
    dbgw_shipments_slug: str = "get-shipment-export"   # escritura: booking nuevo
    dbgw_exists_slug: str = "get-booking"              # lectura: ¿el booking ya existe?
    dbgw_update_slug: str = "update-booking"           # escritura: booking existente
    dbgw_bl_source_slug: str = "consulta-bl"           # lectura: BL pendientes de crear en GANZ
    dbgw_bl_result_slug: str = "confirma-bl"           # escritura: confirma el BL creado en GANZ

    # Blue Pacific (logihub). El token es secreto: solo en el .env.
    bp_base_url: str = "https://boot-dev.logihub.com"
    bp_token: SecretStr = SecretStr("")
    bp_timeout_seconds: float = 15.0
    # Valor del parámetro proveedor_logistico de booking-pendientes, get-booking (y de cualquier
    # otro slug que lo declare) según el proveedor que se procesa. En consulta-bl, la columna
    # proveedor_logistico de cada fila se compara con estos valores para elegir a quién enviar el BL.
    ganz_proveedor_logistico: str = "TRANSOCEANICA"
    # Valor del parámetro :empresa de booking-pendientes (el mismo para todos los proveedores).
    dbgw_pending_empresa: str = ""
    bp_proveedor_logistico: str = "BLUE PACIFIC"
    # Proveedores apagados temporalmente: valores de proveedor_logistico separados por comas
    # (p. ej. "BLUE PACIFIC"). Vacío = todos activos. Requiere reiniciar la API.
    proveedores_deshabilitados: str = ""
    dbgw_timeout_seconds: float = 15.0
    # Slug de lectura que devuelve los bookings pendientes de actualizar.
    dbgw_pending_slug: str = "booking-pendientes"
    # Columna del slug de pendientes que trae el booking (sin distinguir mayúsculas).
    dbgw_pending_booking_column: str = "BOOKING"
    # Máximo de bookings que procesa una ejecución de /sync-pending.
    sync_max_bookings: int = 500

    @field_validator("environment", mode="before")
    @classmethod
    def validate_environment(cls, value: object) -> str:
        # Solo dos valores: un texto como "prod" o "Produccion" no debe dejar la API en modo desarrollo
        # (docs abiertas y mensajes de los proveedores en los logs). Mayúsculas y espacios se ignoran.
        text = str(value or "").strip().lower()
        if text not in ("development", "production"):
            raise ValueError("ENVIRONMENT debe ser development o production")
        return text

    @field_validator("request_timeout_seconds")
    @classmethod
    def validate_timeout(cls, value: float) -> float:
        if not 1 <= value <= 30:
            raise ValueError("REQUEST_TIMEOUT_SECONDS debe estar entre 1 y 30")
        return value

    @field_validator("dbgw_shipments_slug", "dbgw_pending_slug", "dbgw_exists_slug", "dbgw_update_slug",
                     "dbgw_bl_source_slug", "dbgw_bl_result_slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        value = value.strip()
        if value and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", value):
            raise ValueError("Los slugs del DB Gateway solo admiten letras, números, '-' y '_'")
        return value

    @field_validator("dbgw_pending_booking_column")
    @classmethod
    def validate_column(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_$#]{0,127}", value):
            raise ValueError("DBGW_PENDING_BOOKING_COLUMN no es un nombre de columna válido")
        return value

    @field_validator("sync_max_bookings")
    @classmethod
    def validate_sync_max(cls, value: int) -> int:
        if not 1 <= value <= 5000:
            raise ValueError("SYNC_MAX_BOOKINGS debe estar entre 1 y 5000")
        return value

    @field_validator("dbgw_timeout_seconds")
    @classmethod
    def validate_dbgw_timeout(cls, value: float) -> float:
        if not 1 <= value <= 60:
            raise ValueError("DBGW_TIMEOUT_SECONDS debe estar entre 1 y 60")
        return value

    @field_validator("log_max_bytes")
    @classmethod
    def validate_log_max_bytes(cls, value: int) -> int:
        if not 1024 * 1024 <= value <= 1024 * 1024 * 1024:
            raise ValueError("LOG_MAX_BYTES debe estar entre 1048576 (1 MB) y 1073741824 (1 GB)")
        return value

    @field_validator("log_backup_count")
    @classmethod
    def validate_log_backup_count(cls, value: int) -> int:
        if not 1 <= value <= 100:
            raise ValueError("LOG_BACKUP_COUNT debe estar entre 1 y 100")
        return value

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        value = value.strip().upper()
        if value not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ValueError("LOG_LEVEL debe ser DEBUG, INFO, WARNING, ERROR o CRITICAL")
        return value

    @field_validator("api_key")
    @classmethod
    def validate_api_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if raw != raw.strip():
            raise ValueError("API_KEY no debe tener espacios al inicio o al final")
        if len(raw) < 32:
            raise ValueError("API_KEY debe tener al menos 32 caracteres; genere una con "
                             "python -c \"import secrets; print(secrets.token_urlsafe(48))\"")
        if "REEMPLAZAR" in raw.upper():
            raise ValueError("API_KEY tiene el valor de ejemplo; genere una clave propia")
        return value

    @field_validator("ganz_bl_exists_status", mode="before")
    @classmethod
    def validate_exists_status(cls, value):
        if value in (None, ""):
            return None
        status = int(value)
        if not 400 <= status <= 599:
            raise ValueError("GANZ_BL_EXISTS_STATUS debe ser un código HTTP de error (400-599)")
        return status

    @field_validator("bp_token")
    @classmethod
    def normalize_bp_token(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if raw.lower().startswith("bearer "):
            raw = raw[7:].strip()
        return SecretStr(raw)

    @field_validator("bp_timeout_seconds")
    @classmethod
    def validate_bp_timeout(cls, value: float) -> float:
        if not 1 <= value <= 60:
            raise ValueError("BP_TIMEOUT_SECONDS debe estar entre 1 y 60")
        return value

    @field_validator("dbgw_pending_empresa")
    @classmethod
    def validate_pending_empresa(cls, value: str) -> str:
        value = value.strip()
        if value and not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value):
            raise ValueError("DBGW_PENDING_EMPRESA solo admite letras, números, '-' y '_' (máx. 40)")
        return value

    @field_validator("ganz_proveedor_logistico", "bp_proveedor_logistico")
    @classmethod
    def validate_proveedor(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9 ._-]{1,60}", value):
            raise ValueError("El proveedor logístico solo admite letras, números, espacios, '.', '-' y '_'")
        return value

    @field_validator("ganz_api_key")
    @classmethod
    def normalize_ganz_api_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if raw.lower().startswith("bearer "):
            raw = raw[7:].strip()
        return SecretStr(raw)

    @model_validator(mode="after")
    def validate_ganz_auth(self):
        if self.ganz_login_per_request and not self.has_ganz_credentials:
            raise ValueError(
                "GANZ_LOGIN_PER_REQUEST=true requiere GANZ_EMAIL y GANZ_PASSWORD"
            )
        bl = urlparse(self.ganz_bl_url)
        if bl.scheme not in ("https", "http") or not bl.hostname or bl.query or bl.fragment:
            raise ValueError("GANZ_BL_URL no es una URL válida (http/https, sin parámetros)")
        bp = urlparse(self.bp_base_url)
        if bp.scheme not in ("https", "http") or not bp.hostname or bp.path not in ("", "/") or bp.query:
            raise ValueError("BP_BASE_URL debe ser solo esquema y servidor, p. ej. https://boot-dev.logihub.com")
        if self.environment == "production" and bp.scheme != "https":
            raise ValueError("En producción BP_BASE_URL debe usar https")
        dbgw = urlparse(self.dbgw_base_url)
        if dbgw.scheme not in ("https", "http") or not dbgw.hostname:
            raise ValueError("DBGW_BASE_URL no es una URL válida")
        if self.environment == "production" and dbgw.scheme != "https":
            raise ValueError("En producción DBGW_BASE_URL debe usar https")
        if normalize_provider(self.ganz_proveedor_logistico) == normalize_provider(self.bp_proveedor_logistico):
            raise ValueError("GANZ_PROVEEDOR_LOGISTICO y BP_PROVEEDOR_LOGISTICO deben ser distintos")
        unknown = self.disabled_providers - self.known_providers
        if unknown:
            # Falla al arrancar: un valor mal escrito dejaría activo un proveedor que se quiso apagar.
            raise ValueError(
                "PROVEEDORES_DESHABILITADOS tiene valores que no son proveedores conocidos: "
                f"{', '.join(sorted(unknown))}. Valores válidos: {', '.join(sorted(self.known_providers))}"
            )
        if not self.has_ganz_api_key and not self.has_ganz_credentials:
            raise ValueError(
                "Configure GANZ_API_KEY o bien GANZ_EMAIL y GANZ_PASSWORD"
            )
        return self

    @property
    def known_providers(self) -> frozenset[str]:
        """Proveedores con integración (valor de proveedor_logistico normalizado)."""
        return frozenset({normalize_provider(self.ganz_proveedor_logistico),
                          normalize_provider(self.bp_proveedor_logistico)})

    @property
    def disabled_providers(self) -> frozenset[str]:
        return frozenset(v for v in (normalize_provider(x) for x in self.proveedores_deshabilitados.split(",")) if v)

    @property
    def has_ganz_api_key(self) -> bool:
        return bool(self.ganz_api_key.get_secret_value())

    @property
    def has_ganz_credentials(self) -> bool:
        return bool(self.ganz_email.strip() and self.ganz_password.get_secret_value())

    @property
    def allowed_origins(self) -> list[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]

    @property
    def allowed_hosts(self) -> list[str]:
        return [x.strip() for x in self.trusted_hosts.split(",") if x.strip()]

def normalize_provider(value: object) -> str:
    """Valor de proveedor_logistico comparable: sin espacios de más y en mayúsculas."""
    return " ".join(str(value or "").split()).upper()


@lru_cache
def get_settings() -> Settings:
    return Settings()
