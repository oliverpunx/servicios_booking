"""Configuración del Portal de Monitoreo de las APIs de GANZ (Transoceánica) y Blue Pacific.

Todo lo sensible o propio del servidor se lee del archivo .env (ver .env.example). Valores por defecto
seguros: DEBUG apagado, solo 127.0.0.1, cookies HttpOnly/SameSite, sesión que expira por inactividad.
El portal es un proyecto aparte de la API: solo LEE su carpeta (API_DIR) y nunca importa su código.
"""
import os
import re
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)


def env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None:
        raise ImproperlyConfigured(f"Falta la variable {name} en el .env")
    return value.strip()


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in ("1", "true", "si", "sí", "yes"):
        return True
    if value in ("0", "false", "no"):
        return False
    raise ImproperlyConfigured(f"{name} debe ser true o false")


def env_int(name: str, default: int, lo: int, hi: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        raise ImproperlyConfigured(f"{name} debe ser un número entero")
    if not lo <= value <= hi:
        raise ImproperlyConfigured(f"{name} debe estar entre {lo} y {hi}")
    return value


# --- Secretos y modo (A02/A05) -------------------------------------------------------------------
SECRET_KEY = env("PORTAL_SECRET_KEY")
if len(SECRET_KEY) < 50 or "REEMPLAZAR" in SECRET_KEY.upper():
    raise ImproperlyConfigured(
        "PORTAL_SECRET_KEY debe tener al menos 50 caracteres y no ser el valor de ejemplo. Genere una con: "
        "python -c \"import secrets; print(secrets.token_urlsafe(64))\"")
DEBUG = env_bool("PORTAL_DEBUG", False)
ALLOWED_HOSTS = [h.strip() for h in env("PORTAL_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
HTTPS = env_bool("PORTAL_HTTPS", False)  # true solo si el portal está detrás de un proxy HTTPS

# --- Carpeta de la API (solo lectura) ----------------------------------------------------------
API_DIR = Path(env("API_DIR", r"C:\Servicios\api-bookings")).resolve()
API_HEALTH_URL = env("API_HEALTH_URL", "http://127.0.0.1:8077/health")
if not re.fullmatch(r"http://(127\.0\.0\.1|localhost):\d{2,5}/[A-Za-z0-9/_-]*", API_HEALTH_URL):
    # Evita que el portal se use para llamar a otros servidores (A10): solo la API local.
    raise ImproperlyConfigured("API_HEALTH_URL debe ser http://127.0.0.1:<puerto>/... o http://localhost:<puerto>/...")
LOG_READ_MAX_MB = env_int("PORTAL_LOG_READ_MAX_MB", 8, 1, 200)

# --- Aplicaciones --------------------------------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "monitor",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "monitor.middleware.SecurityHeadersMiddleware",
    "monitor.middleware.LoginRequiredMiddleware",
]

ROOT_URLCONF = "portal.urls"
WSGI_APPLICATION = "portal.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "monitor.context.portal",
            ],
        },
    },
]

# --- Base de datos propia del portal (SQLite, WAL para lecturas mientras se sincroniza) -----------
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "portal.sqlite3",
        "OPTIONS": {"timeout": 20, "transaction_mode": "IMMEDIATE",
                    "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;"},
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Autenticación (A07) -------------------------------------------------------------------------
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "monitor:login"
LOGIN_REDIRECT_URL = "monitor:dashboard"
LOGOUT_REDIRECT_URL = "monitor:login"
LOGIN_MAX_FAILURES = env_int("PORTAL_LOGIN_MAX_FALLOS", 5, 3, 20)       # por usuario en la ventana
LOGIN_MAX_FAILURES_IP = env_int("PORTAL_LOGIN_MAX_FALLOS_IP", 20, 5, 200)  # por IP en la ventana
LOGIN_LOCK_MINUTES = env_int("PORTAL_LOGIN_BLOQUEO_MIN", 15, 1, 1440)

# Sesión: expira tras N minutos sin actividad y al cerrar el navegador.
SESSION_COOKIE_AGE = env_int("PORTAL_SESION_MINUTOS", 30, 5, 720) * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_NAME = "portal_sesion"
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_NAME = "portal_csrf"
SESSION_COOKIE_SECURE = HTTPS
CSRF_COOKIE_SECURE = HTTPS
if HTTPS:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
    CSRF_TRUSTED_ORIGINS = [o.strip() for o in env("PORTAL_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

# Cabeceras de seguridad (además de las de SecurityHeadersMiddleware).
SECURE_CONTENT_TYPE_NOSNIFF = True
# same-origin: no filtra URLs a otros sitios y evita que Chrome envíe "Origin: null" en los POST (rompe CSRF).
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 256 * 1024  # el portal no recibe archivos; formularios pequeños

# Ruta de la administración de Django (usuarios y grupos): configurable y solo para superusuarios.
ADMIN_PATH = env("PORTAL_ADMIN_PATH", "gestion/").strip("/") + "/"
if not re.fullmatch(r"[A-Za-z0-9_-]{3,40}/", ADMIN_PATH):
    raise ImproperlyConfigured("PORTAL_ADMIN_PATH solo admite letras, números, '-' y '_'")

# --- Idioma y hora -------------------------------------------------------------------------------
LANGUAGE_CODE = "es"
TIME_ZONE = "America/Guayaquil"
USE_I18N = True
USE_TZ = True

# --- Archivos estáticos (servidos por WhiteNoise, sin CDN) --------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# --- Log propio del portal y auditoría (A09) ----------------------------------------------------
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"std": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "std"},
        "file": {"class": "logging.handlers.RotatingFileHandler", "formatter": "std",
                 "filename": str(LOG_DIR / "portal.log"), "maxBytes": 10 * 1024 * 1024, "backupCount": 5,
                 "encoding": "utf-8", "delay": True},
    },
    "loggers": {
        "portal": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        "django.security": {"handlers": ["console", "file"], "level": "WARNING", "propagate": False},
        "django.request": {"handlers": ["console", "file"], "level": "ERROR", "propagate": False},
    },
}
