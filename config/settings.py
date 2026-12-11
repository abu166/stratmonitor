import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .env import flag, items, load_env
from .production import strong_secret

BASE_DIR = Path(__file__).resolve().parent.parent
load_env(BASE_DIR / ".env")
TESTING = "test" in sys.argv[1:2]
DEBUG = flag("DEBUG")
SECRET_KEY = os.getenv("SECRET_KEY", "").strip()
if TESTING:
    SECRET_KEY = SECRET_KEY or "django-insecure-local-stratmonitor-test-runner-key"
elif DEBUG:
    SECRET_KEY = SECRET_KEY or "django-insecure-local-stratmonitor-development-key-not-for-production"
elif not strong_secret(SECRET_KEY):
    raise ImproperlyConfigured(
        "With DEBUG=False, set SECRET_KEY to a generated key of at least 50 characters. "
        "Development keys and placeholders are not allowed."
    )
ALLOWED_HOSTS = items("ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]" if DEBUG else "")
CSRF_TRUSTED_ORIGINS = items("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
    "django.contrib.messages", "django.contrib.staticfiles",
    *[f"apps.{name}" for name in (
        "core", "accounts", "plan", "reports", "chat", "calendar_app", "contacts",
        "notifications", "analytics", "exports", "imports", "audit", "adminpanel",
    )],
]
MIDDLEWARE = [
    "apps.core.middleware.RequestLogMiddleware",
    "apps.core.middleware.SecurityHeadersMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "apps.core.uploads.UploadLimitsMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.core.middleware.EnsureUserIsActive",
    "apps.core.middleware.SessionLifetimeMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "apps.core.context.navigation",
        "apps.core.context.branding",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

POSTGRES_DB = os.getenv("POSTGRES_DB")
TEST_POSTGRES = TESTING and os.getenv("TEST_DB") == "postgres"
if TEST_POSTGRES and not POSTGRES_DB:
    raise ImproperlyConfigured("TEST_DB=postgres requires POSTGRES_DB.")
if TEST_POSTGRES or (not TESTING and POSTGRES_DB):
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql", "NAME": POSTGRES_DB,
        "USER": os.getenv("POSTGRES_USER", ""), "PASSWORD": os.getenv("POSTGRES_PASSWORD", ""),
        "HOST": os.getenv("POSTGRES_HOST", "localhost"), "PORT": os.getenv("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": 0 if TESTING else 60,
    }}
else:
    if not (TESTING or DEBUG or flag("ALLOW_SQLITE_IN_PRODUCTION")):
        raise ImproperlyConfigured("With DEBUG=False, set POSTGRES_DB or explicitly set ALLOW_SQLITE_IN_PRODUCTION=True.")
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.getenv("SQLITE_PATH") or str(BASE_DIR / "db.sqlite3"),
        "OPTIONS": {"timeout": 20, "transaction_mode": "IMMEDIATE"},
    }}

STORAGE_PRIVATE_ROOT = BASE_DIR / "storage" / "private"
JOBS_EAGER = TESTING or flag("JOBS_EAGER")
if TESTING:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "apps.accounts.validators.LettersAndDigitsValidator"},
]
CSRF_FAILURE_VIEW = "apps.core.errors.csrf_failure"
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "accounts:login"
LOGIN_IP_FAILURE_LIMIT = int(os.getenv("LOGIN_IP_FAILURE_LIMIT", "100"))
if LOGIN_IP_FAILURE_LIMIT < 1:
    raise ImproperlyConfigured("LOGIN_IP_FAILURE_LIMIT must be positive.")
PASSWORD_RESET_TIMEOUT = int(os.getenv("PASSWORD_RESET_TIMEOUT", "86400"))
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND") or (
    "django.core.mail.backends.console.EmailBackend" if DEBUG else "django.core.mail.backends.smtp.EmailBackend"
)
EMAIL_HOST = os.getenv("EMAIL_HOST", "localhost" if DEBUG or TESTING else "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "25"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = flag("EMAIL_USE_TLS")
EMAIL_USE_SSL = flag("EMAIL_USE_SSL")
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "20"))
DEFAULT_FROM_EMAIL = os.getenv(
    "DEFAULT_FROM_EMAIL", "СтратМонитор <no-reply@stratmonitor.test>" if DEBUG or TESTING else "",
)
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/") or (
    "http://localhost:8000" if DEBUG or TESTING else ""
)

LANGUAGE_CODE = "ru"
TIME_ZONE = "Asia/Almaty"
USE_I18N = USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
if not DEBUG and not TESTING:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage",
            "OPTIONS": {"file_permissions_mode": 0o644, "directory_permissions_mode": 0o755},
        },
    }
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = int(os.getenv("SESSION_COOKIE_AGE", "28800"))
SESSION_IDLE_TIMEOUT = int(os.getenv("SESSION_IDLE_TIMEOUT", "3600"))
if min(SESSION_COOKIE_AGE, SESSION_IDLE_TIMEOUT) <= 0:
    raise ImproperlyConfigured("Session timeouts must be positive.")
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not (DEBUG or TESTING)
SECURE_SSL_REDIRECT = not (DEBUG or TESTING)
SECURE_HSTS_SECONDS = 0 if DEBUG else 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = flag("HSTS_INCLUDE_SUBDOMAINS")
SECURE_HSTS_PRELOAD = SECURE_HSTS_INCLUDE_SUBDOMAINS and flag("HSTS_PRELOAD")
# A deployment may opt in to subdomain HSTS and browser preload after reviewing its hostnames.
SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"
if flag("TRUST_PROXY_HTTPS"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

EXPORT_ZIP_MAX_BYTES = int(os.getenv("EXPORT_ZIP_MAX_BYTES", str(2 * 1024**3)))

STRATMONITOR = {
    "organization_name": os.getenv("ORGANIZATION_NAME", "").strip() or "СтратМонитор",
    "partial_weight": 0.5,
    "mail_optional_default": flag("MAIL_OPTIONAL_DEFAULT", default=True),
    "upload_total_mb": int(os.getenv("UPLOAD_TOTAL_MB", "63")),
    "retention_days": {
        key: int(os.getenv(variable, str(default)))
        for key, variable, default in (
            ("exports", "RETENTION_EXPORT_DAYS", 30),
            ("imports", "RETENTION_IMPORT_DAYS", 30),
            ("notifications", "RETENTION_READ_NOTIFICATION_DAYS", 90),
            ("jobs", "RETENTION_JOB_DAYS", 90),
            ("notification_logs", "RETENTION_NOTIFICATION_LOG_DAYS", 365),
        )
    },
    "queue_max_due": int(os.getenv("QUEUE_MAX_DUE", "100")),
    "queue_max_wait_seconds": int(os.getenv("QUEUE_MAX_WAIT_SECONDS", "300")),
    "max_upload_mb": int(os.getenv("MAX_UPLOAD_MB", "20")),
    "allowed_extensions": ("pdf", "doc", "docx", "xls", "xlsx", "jpg", "jpeg", "png"),
    "deadline_horizon_days": 14,
    "import_queue_threshold": 200,
    "rate_limits": {
        "uploads": (30, 60),
        "chat": (20, 60),
        "exports": (5, 60),
        "imports": (5, 60),
        "import-mapping-reads": (5, 60),
        "password-reset": (5, 60),
        "password-link-request": (5, 60),
        "set-password": (5, 60),
        "chat-notification": (1, 600),
        "login-failures": (5, 60),
    },
    "ladder_days": [30, 14, 7, 3, 1, 0],
    "import_max_mb": 10,
    "import_max_rows": 5000,
    "import_max_columns": 256,
    "import_max_cell_span": 100,
    "import_max_logical_cells": 200_000,
    "zip_max_bytes": EXPORT_ZIP_MAX_BYTES,
}

TRUST_PROXY_CLIENT_IP = flag("TRUST_PROXY_CLIENT_IP")

DATA_UPLOAD_MAX_NUMBER_FILES = int(os.getenv("UPLOAD_MAX_FILES", "10"))
DATA_UPLOAD_MAX_MEMORY_SIZE = 1024**2  # Non-file form data and multipart overhead budget.
FILE_UPLOAD_MAX_MEMORY_SIZE = 0  # Stream files to temporary storage.

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"structured": {"()": "apps.core.operational_logging.StructuredFormatter"}},
    "handlers": {
        "stdout": {"class": "logging.StreamHandler", "stream": "ext://sys.stdout", "formatter": "structured"},
    },
    "root": {"handlers": ["stdout"], "level": "WARNING"},
    "loggers": {
        "django": {"handlers": ["stdout"], "level": "WARNING", "propagate": False},
        "django.server": {"handlers": ["stdout"], "level": "WARNING", "propagate": False},
        "apps.core.request": {"handlers": ["stdout"], "level": "INFO", "propagate": False},
        "apps.core.jobs": {"handlers": ["stdout"], "level": "INFO", "propagate": False},
    },
}
