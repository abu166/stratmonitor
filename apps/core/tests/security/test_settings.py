from concurrent.futures import ThreadPoolExecutor
import os
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import global_settings, settings
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase


KEY = "012345abcdefghijKLMNOPQRSTUVWXYZ!@#$%^&*()qrstuvwxyz"


class StartupSettingsTests(SimpleTestCase):
    def load_settings(self, *, testing=False, **overrides):
        with (patch.dict(os.environ, overrides, clear=True), patch("config.env.load_env"),
              patch.object(sys, "argv", ["manage.py", "test" if testing else "check"])):
            return runpy.run_path(str(settings.BASE_DIR / "config/settings.py"), run_name="config.startup_test")

    def test_debug_requires_opt_in(self):
        self.assertFalse(self.load_settings(SECRET_KEY=KEY, POSTGRES_DB="stratmonitor")["DEBUG"])
        self.assertTrue(self.load_settings(DEBUG="True", SECRET_KEY="change-me")["DEBUG"])

    def test_login_ip_failure_limit_defaults_to_one_hundred_and_is_configurable(self):
        self.assertEqual(self.load_settings(DEBUG="True")["LOGIN_IP_FAILURE_LIMIT"], 100)
        self.assertEqual(self.load_settings(DEBUG="True", LOGIN_IP_FAILURE_LIMIT="200")["LOGIN_IP_FAILURE_LIMIT"], 200)
        with self.assertRaisesMessage(ImproperlyConfigured, "LOGIN_IP_FAILURE_LIMIT must be positive"):
            self.load_settings(DEBUG="True", LOGIN_IP_FAILURE_LIMIT="0")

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

    def test_repository_excludes_local_env_and_detects_common_committed_secret_formats(self):
        import shutil
        from pathlib import Path

        if shutil.which("git") is None or not (settings.BASE_DIR / ".git").exists():
            self.skipTest("Git checkout unavailable")

        def git(*args):
            return subprocess.run(["git", *args], cwd=settings.BASE_DIR, capture_output=True, text=True, timeout=5)

        listing = git("ls-files", "-z")
        self.assertEqual(listing.returncode, 0, listing.stderr)
        for name in listing.stdout.rstrip("\0").split("\0"):
            path = Path(name)
            self.assertFalse(path.name == ".env" or path.name.startswith(".env.") and path.name != ".env.example", name)
        self.assertEqual(git("check-ignore", "-q", ".env").returncode, 0)
        placeholders = dict(line.split("=", 1) for line in (settings.BASE_DIR / ".env.example").read_text().splitlines()
                            if line and not line.startswith("#"))
        self.assertEqual(placeholders["SECRET_KEY"], "replace-with-generated-django-secret-key")
        for key in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "EMAIL_HOST_USER", "EMAIL_HOST_PASSWORD",
                    "PUBLIC_BASE_URL", "CSRF_TRUSTED_ORIGINS"):
            self.assertEqual(placeholders[key], "", key)
        signature = "|".join((
            "-----BEGIN (RSA |OPENSSH |EC |DSA |ENCRYPTED )?PRIVATE KEY-----",
            "(AKIA|ASIA)[0-9A-Z]{16}",
            "gh[pousr]_[A-Za-z0-9]{36,}",
            "github_pat_[A-Za-z0-9_]{70,}",
            "xox[baprs]-[A-Za-z0-9-]{12,}",
        ))
        scan = git("grep", "--cached", "-IlE", "-e", signature)
        self.assertEqual(scan.returncode, 1, scan.stdout or scan.stderr)


class ProductionWorkerQuotaTests(TransactionTestCase):
    def test_login_quota_is_shared_by_simultaneous_production_processes(self):
        script = """
import django
django.setup()
import logging
logging.disable(logging.CRITICAL)
from pathlib import Path
import sys
from time import monotonic, sleep
from unittest.mock import patch
from django.test import Client, override_settings
from django.urls import reverse
from django.conf import settings
from apps.audit.models import AuditLog
from apps.core.models import RateLimitBucket

directory, worker = Path(sys.argv[1]), sys.argv[2]
(directory / worker).touch()
deadline = monotonic() + 5
while not all((directory / name).exists() for name in ("worker1", "worker2")):
    if monotonic() > deadline:
        raise TimeoutError("workers did not reach the start barrier")
    sleep(0.01)

client = Client(HTTP_HOST="stratmonitor.example")
data = {"username": "unknown@university.test", "password": "Пароль12345"}
def login():
    storage = {"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}
    with override_settings(STORAGES=settings.STORAGES | storage,
                           PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"]):
        return client.post(reverse("accounts:login"), data, secure=True, REMOTE_ADDR="192.0.2.10")

with patch("apps.core.ratelimit.time", return_value=1_800_000_000) as clock:
    if worker != "check":
        print(",".join(str(login().status_code) for _ in range(3)))
    else:
        clock.return_value += 59.5
        denied = login()
        assert denied.status_code == 429 and denied["Retry-After"] == "1", denied.status_code
        clock.return_value += 0.5
        assert login().status_code == 200
        assert sorted(len(bucket.stamps) for bucket in RateLimitBucket.objects.all()) == [1, 1]
        assert not AuditLog.objects.exists()
"""
        with TemporaryDirectory() as directory:
            env = os.environ | {
                "DJANGO_SETTINGS_MODULE": "config.settings", "DEBUG": "False",
                "SECRET_KEY": KEY, "ALLOW_SQLITE_IN_PRODUCTION": "True",
                "POSTGRES_DB": "", "SQLITE_PATH": os.path.join(directory, "quota.sqlite3"),
                "ALLOWED_HOSTS": "stratmonitor.example", "PUBLIC_BASE_URL": "https://stratmonitor.example",
                "EMAIL_HOST": "smtp.example", "DEFAULT_FROM_EMAIL": "noreply@example.test",
            }
            if connection.vendor == "postgresql":
                # The test runner supplies the isolated database name and committed migrations.
                database = connection.settings_dict
                env.update({f"POSTGRES_{key}": str(database.get(key) or "")
                            for key in ("USER", "PASSWORD", "HOST", "PORT")})
                env.update(POSTGRES_DB=str(database["NAME"]), ALLOW_SQLITE_IN_PRODUCTION="False")
            else:
                # The default runner's in-memory database cannot be shared across processes.
                migration = subprocess.run(
                    [sys.executable, "manage.py", "migrate", "--noinput", "--verbosity=0"],
                    cwd=settings.BASE_DIR, env=env, capture_output=True, text=True, timeout=20,
                )
                self.assertEqual(migration.returncode, 0, migration.stderr)

            def run(worker):
                result = subprocess.run(
                    [sys.executable, "-c", script, directory, worker],
                    cwd=settings.BASE_DIR, env=env, capture_output=True, text=True, timeout=20,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.strip()

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(run, ("worker1", "worker2")))
            self.assertCountEqual(",".join(results).split(","), ["200"] * 5 + ["429"])
            self.assertEqual(run("check"), "")
