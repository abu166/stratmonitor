import os
import sys
from pathlib import Path
root = Path(__file__).resolve().parent
sys.path.insert(0, str(root.parent.parent))
os.environ.update(DJANGO_SETTINGS_MODULE="config.settings", DEBUG="True", POSTGRES_DB="", SQLITE_PATH=str(root/"demo.sqlite3"), SECRET_KEY="scratch-demo-only", ALLOWED_HOSTS="testserver", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", JOBS_EAGER="False", SECURE_SSL_REDIRECT="False")
import django
django.setup()
from django.conf import settings
from django.test import override_settings
settings.STORAGE_PRIVATE_ROOT = root / "private"
