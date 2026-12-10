import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory

from django.conf import settings
from django.test import SimpleTestCase


KEY = "012345abcdefghijKLMNOPQRSTUVWXYZ!@#$%^&*()qrstuvwxyz"


class StartupSettingsTests(SimpleTestCase):
    def load_settings(self, **overrides):
        env = {key: value for key, value in os.environ.items() if key not in {
            "DEBUG", "SECRET_KEY", "POSTGRES_DB", "ALLOW_SQLITE_IN_PRODUCTION",
        }}
        return subprocess.run(
            [sys.executable, "-c", (
                "import json\n"
                "from unittest.mock import patch\n"
                "with patch('config.env.load_env'):\n"
                "    from config import settings\n"
                "    print(json.dumps([settings.DEBUG, settings.DATABASES['default']['ENGINE'],"
                "                      settings.SESSION_COOKIE_SECURE, settings.CSRF_COOKIE_SECURE,"
                "                      settings.SESSION_COOKIE_HTTPONLY, settings.SESSION_COOKIE_SAMESITE]))\n"
            )],
            cwd=settings.BASE_DIR, env=env | overrides, capture_output=True, text=True, check=False,
        )

    def test_debug_requires_opt_in(self):
        result = self.load_settings(SECRET_KEY=KEY, POSTGRES_DB="stratmonitor")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)[0])
        result = self.load_settings(DEBUG="True", SECRET_KEY="change-me")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)[0])

    def test_production_requires_postgres_or_explicit_sqlite_opt_in(self):
        for opt_in in ("", "False"):
            result = self.load_settings(SECRET_KEY=KEY, ALLOW_SQLITE_IN_PRODUCTION=opt_in)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("POSTGRES_DB", result.stderr)
        result = self.load_settings(SECRET_KEY=KEY, ALLOW_SQLITE_IN_PRODUCTION="True")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)[1], "django.db.backends.sqlite3")

    def test_production_cookies_are_secure(self):
        result = self.load_settings(SECRET_KEY=KEY, POSTGRES_DB="stratmonitor")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [False, "django.db.backends.postgresql", True, True, True, "Lax"])

    def test_production_rejects_missing_and_placeholder_secrets(self):
        for env in ({}, {"SECRET_KEY": ""}, {"SECRET_KEY": "replace-with-generated-django-secret-key"},
                    {"SECRET_KEY": "Django-Insecure-abcdefghijklmnopqrstuvwxyz0123456789!"},
                    {"SECRET_KEY": "CHANGE_ME_before_production_abcdefghijklmnopqrstuvwxyz0123456789!"},
                    {"SECRET_KEY": "production-change_me-abcdefghijklmnopqrstuvwxyz0123456789!"}):
            with self.subTest(env=env):
                result = self.load_settings(DEBUG="False", **env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("ImproperlyConfigured", result.stderr)
                self.assertIn("SECRET_KEY", result.stderr)

    def test_password_request_quota_is_shared_across_processes(self):
        script = """
import sys
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.test import RequestFactory
from apps.core.ratelimit import rate_limit
request = RequestFactory().post("/", REMOTE_ADDR="192.0.2.10")
request.user = AnonymousUser()
view = rate_limit("password-reset", 5, 60)(lambda request: HttpResponse())
print(",".join(str(view(request).status_code) for _ in range(int(sys.argv[1]))))
"""
        with TemporaryDirectory() as directory:
            env = os.environ | {
                "DJANGO_SETTINGS_MODULE": "config.settings", "DEBUG": "True",
                "POSTGRES_DB": "", "RATE_LIMIT_CACHE_DIR": directory,
            }
            for count, expected in (("3", "200,200,200"), ("3", "200,200,429")):
                result = subprocess.run(
                    [sys.executable, "-c", "import django; django.setup()\n" + script, count],
                    cwd=settings.BASE_DIR, env=env, capture_output=True, text=True, timeout=20,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected)
