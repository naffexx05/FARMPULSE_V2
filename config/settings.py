"""
Django settings for config project (FarmPulse Malawi).
Hardened for both local development and production deployment.
"""

import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
from django.core.exceptions import ImproperlyConfigured

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Load .env file — credentials are never committed to git
# ---------------------------------------------------------------------------
_env_path = BASE_DIR / '.env'
if _env_path.exists():
    for _line in _env_path.read_text(encoding='utf-8').splitlines():
        _line = _line.strip()
        if _line and not _line.startswith('#') and '=' in _line:
            _k, _v = _line.split('=', 1)
            os.environ.setdefault(_k.strip(), _v.strip())

# External integration credentials (set in .env or hosting environment)
WFP_CLIENT_ID = os.environ.get('WFP_CLIENT_ID', '')
WFP_CLIENT_SECRET = os.environ.get('WFP_CLIENT_SECRET', '')
USSD_WEBHOOK_SECRET = os.environ.get('USSD_WEBHOOK_SECRET', '')

# ---------------------------------------------------------------------------
# Environment detection & Core Security
# ---------------------------------------------------------------------------
_is_cloud_runtime = bool(
    os.environ.get("RENDER")
    or os.environ.get("RAILWAY_ENVIRONMENT")
    or os.environ.get("FLY_APP_NAME")
)
DEBUG = os.environ.get("DEBUG", "False" if _is_cloud_runtime else "True").lower() in (
    "true", "1", "yes"
)

# Never run production with a hardcoded/insecure secret key
_env_secret_key = os.environ.get("SECRET_KEY", "").strip()
if not DEBUG:
    if not _env_secret_key or _env_secret_key.startswith("django-insecure-") or len(_env_secret_key) < 32:
        raise ImproperlyConfigured(
            "A strong SECRET_KEY environment variable (>= 32 chars) must be set when DEBUG=False."
        )
    SECRET_KEY = _env_secret_key
else:
    SECRET_KEY = _env_secret_key or "django-insecure-local-dev-only-farmpulse-change-in-production"

# Hosts — never allow wildcard '*' in production
_raw_hosts = os.environ.get("ALLOWED_HOSTS", "").strip()
if _raw_hosts:
    ALLOWED_HOSTS = [h.strip() for h in _raw_hosts.split(",") if h.strip() and (DEBUG or h.strip() != "*")]
elif DEBUG:
    ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"]
else:
    ALLOWED_HOSTS = []

for _platform_host in (
    os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip(),
    os.environ.get("RAILWAY_PUBLIC_DOMAIN", "").strip(),
):
    if _platform_host and _platform_host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_platform_host)

# Toggle demo helpers (auto-seeding / demo credential autofill)
DEMO_MODE = os.environ.get("DEMO_MODE", "True" if DEBUG else "False").lower() in (
    "true", "1", "yes"
)

# Customizable admin path so production can obscure the Django admin URL
ADMIN_URL = os.environ.get("DJANGO_ADMIN_URL", "admin/").strip("/") + "/"


# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "core",
    "farms",
    "climate",
    "market",
    "planner",
    "innovation",
    "journey",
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
    "core.middleware.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "farms.context_processors.active_farm_context",
                "core.context_processors.notifications_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# Database — supports DATABASE_URL (PostgreSQL on Render/Railway) with local SQLite fallback
def _parse_database_url(url_str):
    parsed = urlparse(url_str)
    scheme = parsed.scheme.lower()
    if scheme in ("postgres", "postgresql", "pgsql"):
        query = parse_qs(parsed.query)
        options = {}
        sslmode = query.get("sslmode", [None])[0]
        if sslmode:
            options["sslmode"] = sslmode
        elif not DEBUG:
            options["sslmode"] = "require"
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(parsed.path.lstrip("/")),
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname or "localhost",
            "PORT": str(parsed.port or 5432),
            "CONN_MAX_AGE": 60,
            "OPTIONS": options,
        }
    if scheme == "sqlite":
        db_path = parsed.path or ""
        if db_path.startswith("//"):
            db_path = db_path[1:]
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": db_path or (BASE_DIR / "db.sqlite3"),
            "OPTIONS": {"timeout": 20},
        }
    raise ImproperlyConfigured(f"Unsupported DATABASE_URL scheme: {scheme!r}")


_database_url = os.environ.get("DATABASE_URL", "").strip()
if _database_url:
    DATABASES = {"default": _parse_database_url(_database_url)}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
            "OPTIONS": {
                "timeout": 20,
            },
        }
    }

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "farmpulse-cache",
    }
}


# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# Internationalization
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Blantyre"
USE_I18N = True
USE_TZ = True


# Static files (CSS, JavaScript, Images) — Django 5.1 STORAGES format
STATIC_URL = "static/"
STATICFILES_DIRS = [
    BASE_DIR / "static",
]
STATIC_ROOT = BASE_DIR / "staticfiles"

_IS_TEST = "test" in sys.argv

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if _IS_TEST
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}


# Request size limits (mitigate DoS via oversized payloads)
DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024  # 2 MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024  # 2 MB


# Cross-Origin and CSRF trusted origins
_raw_csrf = os.environ.get("CSRF_TRUSTED_ORIGINS", "").strip()
if _raw_csrf:
    CSRF_TRUSTED_ORIGINS = [o.strip() for o in _raw_csrf.split(",") if o.strip()]
else:
    CSRF_TRUSTED_ORIGINS = [
        "https://*.onrender.com",
        "https://*.railway.app",
        "https://*.up.railway.app",
    ]
    if DEBUG:
        CSRF_TRUSTED_ORIGINS += [
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ]


# Session, Cookie & Security Header Hardening
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 12  # 12 hours
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = False  # Required so AJAX JS (Mlimi AI) can send X-CSRFToken
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = os.environ.get("SECURE_SSL_REDIRECT", "True").lower() in (
        "true", "1", "yes"
    )
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True


# Logging — stream errors cleanly to stdout for cloud log collectors
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "[{asctime}] {levelname} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO" if not DEBUG else "WARNING",
    },
    "loggers": {
        "django.security": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "django.request": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },
    },
}


# Optional hybrid LLM backing for Mlimi AI (falls back to verified deterministic engine when empty)
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

# Default primary key field type
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/accounts/login/"
