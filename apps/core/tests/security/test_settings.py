import os
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import global_settings, settings
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import SimpleTestCase


KEY = "012345abcdefghijKLMNOPQRSTUVWXYZ!@#$%^&*()qrstuvwxyz"


class StartupSettingsTests(SimpleTestCase):
    def load_settings(self, *, testing=False, **overrides):
        with (patch.dict(os.environ, overrides, clear=True), patch("config.env.load_env"),
              patch.object(sys, "argv", ["manage.py", "test" if testing else "check"])):
            return runpy.run_path(str(settings.BASE_DIR / "config/settings.py"), run_name="config.startup_test")

    def test_debug_requires_opt_in(self):
        self.assertFalse(self.load_settings(SECRET_KEY=KEY, POSTGRES_DB="stratmonitor")["DEBUG"])
        self.assertTrue(self.load_settings(DEBUG="True", SECRET_KEY="change-me")["DEBUG"])

    def test_production_requires_postgres_or_explicit_sqlite_opt_in(self):
        for opt_in in ("", "False"):
            with self.subTest(opt_in=opt_in), self.assertRaisesMessage(ImproperlyConfigured, "POSTGRES_DB"):
                self.load_settings(SECRET_KEY=KEY, ALLOW_SQLITE_IN_PRODUCTION=opt_in)
        configured = self.load_settings(SECRET_KEY=KEY, ALLOW_SQLITE_IN_PRODUCTION="True")
        self.assertEqual(configured["DATABASES"]["default"]["ENGINE"], "django.db.backends.sqlite3")

    def test_production_cookies_are_secure(self):
        configured = self.load_settings(SECRET_KEY=KEY, POSTGRES_DB="stratmonitor")
        self.assertEqual([
            configured["DEBUG"], configured["DATABASES"]["default"]["ENGINE"],
            configured["SESSION_COOKIE_SECURE"], configured["CSRF_COOKIE_SECURE"],
            configured["SESSION_COOKIE_HTTPONLY"], configured["SESSION_COOKIE_SAMESITE"],
        ], [False, "django.db.backends.postgresql", True, True, True, "Lax"])

    def test_production_manifest_storage_and_default_session_limits(self):
        configured = self.load_settings(SECRET_KEY=KEY, POSTGRES_DB="stratmonitor")
        backend = configured["STORAGES"]["staticfiles"]
        self.assertEqual(backend["BACKEND"], "django.contrib.staticfiles.storage.ManifestStaticFilesStorage")
        self.assertEqual(backend["OPTIONS"]["directory_permissions_mode"], 0o755)
        self.assertEqual((configured["SESSION_COOKIE_AGE"], configured["SESSION_IDLE_TIMEOUT"]), (28800, 3600))
        self.assertFalse(configured["SECURE_HSTS_INCLUDE_SUBDOMAINS"])
        self.assertFalse(configured["SECURE_HSTS_PRELOAD"])

    def test_test_runner_selects_postgres_only_when_requested(self):
        expected_vendor = "postgresql" if os.getenv("TEST_DB") == "postgres" else "sqlite"
        self.assertEqual(connection.vendor, expected_vendor)
        env = {
            "POSTGRES_DB": "stratmonitor", "POSTGRES_USER": "runner", "POSTGRES_PASSWORD": "fixture",
            "POSTGRES_HOST": "/private/tmp/postgresql", "POSTGRES_PORT": "6543",
        }
        default = self.load_settings(testing=True, **env)["DATABASES"]["default"]
        self.assertEqual(default["ENGINE"], "django.db.backends.sqlite3")
        postgres = self.load_settings(testing=True, TEST_DB="postgres", **env)["DATABASES"]["default"]
        self.assertEqual(postgres, {
            "ENGINE": "django.db.backends.postgresql", "NAME": "stratmonitor", "USER": "runner",
            "PASSWORD": "fixture", "HOST": "/private/tmp/postgresql", "PORT": "6543", "CONN_MAX_AGE": 0,
        })
        with self.assertRaisesMessage(ImproperlyConfigured, "TEST_DB=postgres requires POSTGRES_DB"):
            self.load_settings(testing=True, TEST_DB="postgres")

    def test_readme_disables_access_logging_in_password_setup_location(self):
        readme = (settings.BASE_DIR / "README.md").read_text()
        location = readme.split("location ^~ /accounts/set-password/ {", 1)[1].split("}", 1)[0]
        self.assertIn("access_log off;", location)
        self.assertIn("proxy_pass http://127.0.0.1:8000;", location)

    def test_production_rejects_missing_and_placeholder_secrets(self):
        for env in ({}, {"SECRET_KEY": ""}, {"SECRET_KEY": "replace-with-generated-django-secret-key"},
                    {"SECRET_KEY": "Django-Insecure-abcdefghijklmnopqrstuvwxyz0123456789!"},
                    {"SECRET_KEY": "CHANGE_ME_before_production_abcdefghijklmnopqrstuvwxyz0123456789!"},
                    {"SECRET_KEY": "production-change_me-abcdefghijklmnopqrstuvwxyz0123456789!"}):
            with self.subTest(env=env), self.assertRaisesMessage(ImproperlyConfigured, "SECRET_KEY"):
                self.load_settings(DEBUG="False", **env)

    def test_fast_hasher_is_used_only_by_the_test_runner(self):
        fast = "django.contrib.auth.hashers.MD5PasswordHasher"
        self.assertEqual(settings.PASSWORD_HASHERS, [fast])
        self.assertEqual(self.load_settings(testing=True)["PASSWORD_HASHERS"], [fast])
        for configured in (self.load_settings(DEBUG="True"), self.load_settings(SECRET_KEY=KEY, POSTGRES_DB="test")):
            self.assertNotIn(fast, configured.get("PASSWORD_HASHERS", global_settings.PASSWORD_HASHERS))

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
                "DJANGO_SETTINGS_MODULE": "config.settings", "DEBUG": "False",
                "SECRET_KEY": KEY, "ALLOW_SQLITE_IN_PRODUCTION": "True",
                "POSTGRES_DB": "", "SQLITE_PATH": os.path.join(directory, "quota.sqlite3"),
            }
            migration = subprocess.run(
                [sys.executable, "manage.py", "migrate", "core", "--noinput", "--verbosity=0"],
                cwd=settings.BASE_DIR, env=env, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(migration.returncode, 0, migration.stderr)
            for count, expected in (("3", "200,200,200"), ("3", "200,200,429")):
                result = subprocess.run(
                    [sys.executable, "-c", "import django; django.setup()\n" + script, count],
                    cwd=settings.BASE_DIR, env=env, capture_output=True, text=True, timeout=20,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected)
