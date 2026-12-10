import os
import re
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .env import flag, items, load_env

BASE_DIR = Path(__file__).resolve().parent.parent
load_env(BASE_DIR / ".env")
TESTING = "test" in sys.argv[1:2]
DEBUG = flag("DEBUG")
SECRET_KEY = os.getenv("SECRET_KEY", "").strip()
if TESTING:
    SECRET_KEY = SECRET_KEY or "django-insecure-local-stratmonitor-test-runner-key"
elif DEBUG:
    SECRET_KEY = SECRET_KEY or "django-insecure-local-stratmonitor-development-key-not-for-production"
else:
    key_marker = re.sub(r"[^a-z0-9]", "", SECRET_KEY.lower())
    placeholder = any(marker in key_marker for marker in (
        "djangoinsecure", "changeme", "changethis", "replacewith", "placeholder",
    )) or key_marker.startswith(("development", "devkey", "devsecret", "testkey", "testsecret", "yoursecret"))
    if len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5 or placeholder:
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
    "apps.core.middleware.SecurityHeadersMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.core.middleware.EnsureUserIsActive",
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

if not TESTING and os.getenv("POSTGRES_DB"):
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql", "NAME": os.environ["POSTGRES_DB"],
        "USER": os.getenv("POSTGRES_USER", ""), "PASSWORD": os.getenv("POSTGRES_PASSWORD", ""),
        "HOST": os.getenv("POSTGRES_HOST", "localhost"), "PORT": os.getenv("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": 60,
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
RATE_LIMIT_CACHE_DIR = Path(os.getenv("RATE_LIMIT_CACHE_DIR") or STORAGE_PRIVATE_ROOT / "cache")
CACHES = {"default": {
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache" if TESTING else
    "django.core.cache.backends.filebased.FileBasedCache",
    "LOCATION": "stratmonitor-tests" if TESTING else str(RATE_LIMIT_CACHE_DIR),
    "OPTIONS": {"MAX_ENTRIES": 100_000},
}}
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
PASSWORD_RESET_TIMEOUT = int(os.getenv("PASSWORD_RESET_TIMEOUT", "86400"))
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND") or (
    "django.core.mail.backends.console.EmailBackend" if DEBUG else "django.core.mail.backends.smtp.EmailBackend"
)
EMAIL_HOST = os.getenv("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "25"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = flag("EMAIL_USE_TLS")
EMAIL_TIMEOUT = 20
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "СтратМонитор <no-reply@stratmonitor.test>")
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
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not (DEBUG or TESTING)
SECURE_SSL_REDIRECT = not (DEBUG or TESTING)
SECURE_HSTS_SECONDS = 0 if DEBUG else 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = SECURE_HSTS_PRELOAD = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"
if flag("TRUST_PROXY_HTTPS"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

STRATMONITOR = {
    "organization_name": os.getenv("ORGANIZATION_NAME", "").strip() or "СтратМонитор",
    "partial_weight": 0.5,
    "mail_optional_default": flag("MAIL_OPTIONAL_DEFAULT", default=True),
    "max_upload_mb": int(os.getenv("MAX_UPLOAD_MB", "20")),
    "allowed_extensions": ("pdf", "doc", "docx", "xls", "xlsx", "jpg", "jpeg", "png"),
    "ladder_days": [30, 14, 7, 3, 1, 0],
    "import_max_mb": 10,
    "import_max_rows": 5000,
    "import_max_columns": 256,
    "import_max_cell_span": 100,
    "import_max_logical_cells": 200_000,
    "zip_max_bytes": 2 * 1024**3,
}

TRUST_PROXY_CLIENT_IP = flag("TRUST_PROXY_CLIENT_IP")
