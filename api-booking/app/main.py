import asyncio
import logging
import re
import secrets
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import get_settings
from .ganz_client import ganz_client
from .logging_setup import BASE_DIR, setup_logging
from .process_lock import ProcessLock
from .schemas import BLIn
from .bl_sync import sync_pending_bls
from .bluepacific_client import bluepacific_client
from .bluepacific_sync import save_booking, sync_pending_bookings
from .shipments_sync import BOOKING_RE, sync_pending, sync_single

settings = get_settings()
log_path = setup_logging(settings)
logger = logging.getLogger("ganz_api")

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("API iniciada environment=%s log_file=%s", settings.environment, log_path or "solo consola")
    if settings.disabled_providers:
        logger.warning("Proveedores DESHABILITADOS (PROVEEDORES_DESHABILITADOS): %s",
                       ", ".join(sorted(settings.disabled_providers)))
    yield
    logger.info("API detenida")

app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    docs_url="/docs" if settings.environment != "production" else None,
    redoc_url="/redoc" if settings.environment != "production" else None,
    openapi_url="/openapi.json" if settings.environment != "production" else None,
    lifespan=lifespan,
)

app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=settings.allowed_hosts or ["localhost"],
)
if settings.allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Content-Type", "X-API-Key", "X-Request-ID"],
        max_age=600,
    )

DOCS_PATHS = {"/docs", "/redoc", "/docs/oauth2-redirect"}
DOCS_CSP = (
    "default-src 'none'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
    "font-src https://fonts.gstatic.com; "
    "img-src 'self' data: https://fastapi.tiangolo.com https://cdn.redoc.ly; "
    "connect-src 'self'; "
    "worker-src 'self' blob:; "
    "frame-ancestors 'none'"
)

REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,80}")

@app.middleware("http")
async def security_and_request_id(request: Request, call_next):
    # Solo se acepta un X-Request-ID simple; cualquier otro valor se reemplaza (evita texto engañoso en logs).
    incoming = request.headers.get("X-Request-ID", "")
    request_id = incoming if REQUEST_ID_RE.fullmatch(incoming) else str(uuid.uuid4())
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    # Declarar UTF-8: sin charset, PowerShell 5.1 (Invoke-RestMethod) lee el JSON como Latin-1
    # y los scripts escriben "invÃ¡lidos" en vez de "inválidos".
    if response.headers.get("content-type", "").split(";")[0].strip().lower() == "application/json":
        response.headers["content-type"] = "application/json; charset=utf-8"
    if request.url.path in DOCS_PATHS:
        # Swagger UI / ReDoc cargan JS y CSS desde CDN y usan un script inline.
        # Solo existen fuera de producción.
        response.headers["Content-Security-Policy"] = DOCS_CSP
    else:
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    return response

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    # Evitar reflejar valores enviados por el usuario en los errores.
    return JSONResponse(status_code=422, content={"detail": "Solicitud inválida: revise los campos y tipos enviados."})

@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Error inesperado request_id=%s", getattr(request.state, "request_id", "n/d"))
    return JSONResponse(status_code=500, content={"detail": "Error interno del servidor"})

async def require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")):
    expected = settings.api_key.get_secret_value()
    if not x_api_key or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Credenciales de API inválidas")

@app.get("/health", tags=["Sistema"])
async def health():
    return {"status": "ok"}

@app.post("/api/v1/auth/login", tags=["Autenticación"], dependencies=[Depends(require_api_key)])
async def login_to_ganz():
    """Valida acceso a GANZ y mantiene el token del proveedor solo en el servidor."""
    if ganz_client.auth_mode == "login_per_request":
        await ganz_client.login()
        return {"message": "Autenticación con GANZ correcta (login en cada solicitud)",
                "auth_mode": "login_per_request"}
    await ganz_client.get_token()
    if ganz_client.auth_mode == "api_key":
        return {"message": "Usando GANZ_API_KEY configurado", "auth_mode": "api_key"}
    return {"message": "Autenticación con GANZ correcta", "auth_mode": "credentials"}

def validate_booking(booking: str) -> str:
    if not BOOKING_RE.fullmatch(booking):
        raise HTTPException(status_code=422, detail="Booking inválido")
    return booking

@app.get("/api/v1/shipments/{booking}", tags=["BL"], dependencies=[Depends(require_api_key)])
async def get_shipment(booking: str):
    return await ganz_client.call("GET", "/shipment", params={"booking": validate_booking(booking)})

_pending_lock = asyncio.Lock()
# Candado entre procesos (varios workers de uvicorn): una sola consulta de GANZ a la vez en todo el servidor.
_pending_process_lock = ProcessLock(BASE_DIR / "data" / "locks" / "shipments-sync.lock")

@app.post("/api/v1/shipments/sync-pending", tags=["BL"], dependencies=[Depends(require_api_key)])
async def sync_pending_shipments():
    """booking-pendientes -> GANZ /shipment por booking -> get-shipment-export por booking."""
    if _pending_lock.locked() or not _pending_process_lock.acquire():
        raise HTTPException(status_code=409, detail="Ya hay una sincronización de pendientes en curso")
    try:
        async with _pending_lock:
            return await sync_pending()
    finally:
        _pending_process_lock.release()

@app.post("/api/v1/shipments/{booking}/sync", tags=["BL"], dependencies=[Depends(require_api_key)])
async def sync_shipment_to_oracle(booking: str, empresa: str | None = None):
    """Un solo booking: GANZ /shipment -> get-shipment-export.

    `empresa` (opcional) se envía si get-shipment-export la declara, como en el proceso de pendientes.
    """
    context = None
    if empresa is not None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", empresa):
            raise HTTPException(status_code=422, detail="Empresa inválida")
        context = {"empresa": empresa}
    return await sync_single(validate_booking(booking), context=context)

_bl_lock = asyncio.Lock()
# Candado entre procesos (varios workers de uvicorn): una sola creación de BL a la vez en todo el servidor.
_bl_process_lock = ProcessLock(BASE_DIR / "data" / "locks" / "bl-sync.lock")

@app.post("/api/v1/bl/sync-pending", tags=["BL"], dependencies=[Depends(require_api_key)])
async def sync_pending_bls_endpoint():
    """consulta-bl -> cada BL al proveedor de su proveedor_logistico (TRANSOCEANICA: GANZ POST GANZ_BL_URL;
    BLUE PACIFIC: GET por booking (HBL) + POST por HBL) -> DBGW_BL_RESULT_SLUG si el proveedor lo aceptó."""
    if _bl_lock.locked() or not _bl_process_lock.acquire():
        raise HTTPException(status_code=409, detail="Ya hay una creación de BL en curso")
    try:
        async with _bl_lock:
            return await sync_pending_bls()
    finally:
        _bl_process_lock.release()

# ------------------------------------------------------------------ Blue Pacific

@app.get("/api/v1/bluepacific/orders/{booking}", tags=["Blue Pacific"], dependencies=[Depends(require_api_key)])
async def bp_get_order(booking: str):
    """Consulta un booking en Blue Pacific (solo lectura)."""
    return await bluepacific_client.get_order(validate_booking(booking))

@app.post("/api/v1/bluepacific/{booking}/sync", tags=["Blue Pacific"], dependencies=[Depends(require_api_key)])
async def bp_sync_one(booking: str):
    """Consulta un booking en Blue Pacific y lo actualiza (update-booking) o registra (get-shipment)."""
    return await save_booking(validate_booking(booking))

_bp_pending_lock = asyncio.Lock()
# Candado entre procesos: una sola consulta de Blue Pacific a la vez en todo el servidor.
_bp_pending_process_lock = ProcessLock(BASE_DIR / "data" / "locks" / "bp-sync.lock")

@app.post("/api/v1/bluepacific/sync-pending", tags=["Blue Pacific"], dependencies=[Depends(require_api_key)])
async def bp_sync_pending():
    """booking-pendientes (BLUE PACIFIC) -> GET Blue Pacific -> get-booking -> update-booking o get-shipment."""
    if _bp_pending_lock.locked() or not _bp_pending_process_lock.acquire():
        raise HTTPException(status_code=409, detail="Ya hay una consulta de Blue Pacific en curso")
    try:
        async with _bp_pending_lock:
            return await sync_pending_bookings()
    finally:
        _bp_pending_process_lock.release()

@app.post("/api/v1/bl", tags=["BL"], status_code=201, dependencies=[Depends(require_api_key)])
async def create_bl(body: BLIn):
    return await ganz_client.call("POST", settings.ganz_bl_url, json_body=body.model_dump())

@app.put("/api/v1/bl", tags=["BL"], dependencies=[Depends(require_api_key)])
async def update_bl(body: BLIn):
    # Mismo endpoint que la creación (GANZ_BL_URL), con PUT.
    return await ganz_client.call("PUT", settings.ganz_bl_url, json_body=body.model_dump())
