import json
import logging
import re
import sys
from datetime import timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from django.conf import settings
from django.core.checks import Tags, run_checks
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.enums import Role
from apps.core.operational_logging import StructuredFormatter
from apps.core.tests.factories import make_event, make_user


class ProbeTests(TestCase):
    def test_public_liveness_with_session_cookie_bypasses_db_and_rate_limit(self):
        self.client.force_login(make_user())
        with self.assertNumQueries(0):
            for _attempt in range(7):
                response = self.client.get("/healthz")
                self.assertEqual(response.content, b"ok\n")
            self.assertEqual(self.client.head("/healthz").status_code, 200)
            self.assertEqual(self.client.post("/healthz").status_code, 405)
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_ready_success_and_generic_db_error(self):
        response = self.client.get("/readyz")
        self.assertEqual((response.status_code, response.content), (200, b"ok\n"))
        with patch("apps.core.health.probe_database", side_effect=DatabaseError("Private connection details")):
            response = Client().get("/readyz")
        self.assertEqual((response.status_code, response.content), (503, b"unavailable\n"))

    def test_readiness_wait_is_bounded_even_when_database_connection_hangs(self):
        unblock, started, stopped = Event(), Event(), Event()

        def stalled():
            started.set()
            unblock.wait(timeout=5)
            stopped.set()
            return True

        try:
            with patch("apps.core.health.probe_database", side_effect=stalled) as probe, \
                    patch("apps.core.health.PROBE_TIMEOUT", 0.05):
                self.assertEqual(self.client.get("/readyz").status_code, 503)
                self.assertTrue(started.is_set())
                self.assertEqual(self.client.get("/readyz").status_code, 503)
                self.assertEqual(probe.call_count, 1)
        finally:
            unblock.set()
            stopped.wait(timeout=5)


class RequestLoggingTests(TestCase):
    def test_structured_logs_echo_request_id_and_omit_secrets(self):
        token = "secret-credentials-in-path"
        request_id = "0123456789abcdef0123456789abcdef"
        with self.assertLogs("apps.core.request", level="INFO") as logs:
            response = self.client.get(f"/accounts/set-password/invalid/{token}/?password=query-secret",
                                       headers={"X-Request-ID": request_id, "Cookie": "password=cookie-secret"})
        self.assertEqual(response["X-Request-ID"], request_id)
        line = StructuredFormatter().format(logs.records[0])
        details = json.loads(line)
        self.assertEqual((details["route"], details["status_code"], details["request_id"]),
                         ("accounts:set_password", response.status_code, request_id))
        self.assertNotRegex(line, r"secret|/accounts/set-password/")
        generated = self.client.get("/healthz", headers={"X-Request-ID": "password=invalid"})["X-Request-ID"]
        self.assertTrue(re.fullmatch(r"[0-9a-f]{32}", generated))

    def test_formatter_discards_raw_error_messages_and_tracebacks(self):
        try:
            raise ValueError("private password=secret")
        except ValueError:
            record = logging.LogRecord("django.request", logging.ERROR, __file__, 1,
                                       "raw /accounts/set-password/uid/token/", (), sys.exc_info())
        line = StructuredFormatter().format(record)
        self.assertNotIn("secret", line)
        self.assertNotIn("token", line)
        self.assertEqual(json.loads(line)["level"], "ERROR")


class PreflightTests(SimpleTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(
            DEBUG=False, SECRET_KEY="0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ!",
            PUBLIC_BASE_URL="https://monitor.example.kz", ALLOWED_HOSTS=["monitor.example.kz"],
            CSRF_TRUSTED_ORIGINS=["https://monitor.example.kz"], EMAIL_HOST="relay.example.kz",
            DEFAULT_FROM_EMAIL="СтратМонитор <notify@example.kz>", EMAIL_USE_TLS=True, EMAIL_USE_SSL=False,
            EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend", STORAGE_PRIVATE_ROOT=self.root,
            TRUST_PROXY_CLIENT_IP=True, SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
        ))
        self.enterContext(patch.dict(settings.DATABASES, {
            "default": {"ENGINE": "django.db.backends.postgresql"},
        }))

    def test_valid_for_management_command_and_deployment_check_without_connecting(self):
        output = StringIO()
        call_command("preflight", stdout=output)
        self.assertIn("Настройки рабочей среды проверены", output.getvalue())
        self.assertFalse([issue for issue in run_checks(tags=[Tags.security], include_deployment_checks=True)
                          if issue.id.startswith("stratmonitor.")])

    @override_settings(TRUST_PROXY_CLIENT_IP=False, SECURE_PROXY_SSL_HEADER=None)
    def test_proxy_trust_warnings_do_not_fail_preflight(self):
        output, warnings = StringIO(), StringIO()
        call_command("preflight", stdout=output, stderr=warnings)
        self.assertIn("Настройки рабочей среды проверены", output.getvalue())
        self.assertIn("stratmonitor.W001", warnings.getvalue())
        self.assertIn("TRUST_PROXY_CLIENT_IP=True", warnings.getvalue())
        self.assertIn("stratmonitor.W002", warnings.getvalue())
        self.assertIn("TRUST_PROXY_HTTPS=True", warnings.getvalue())

    def test_rejects_insecure_or_mismatched_settings_and_prints_no_secrets(self):
        cases = (
            ({"DEBUG": True}, "E001"),
            ({"SECRET_KEY": "placeholder-value"}, "E002"),
            ({"PUBLIC_BASE_URL": "http://monitor.example.kz"}, "E004"),
            ({"PUBLIC_BASE_URL": "https://monitor.example.kz/path"}, "E004"),
            ({"PUBLIC_BASE_URL": "https://secret@monitor.example.kz"}, "E004"),
            ({"ALLOWED_HOSTS": ["*.example.kz"]}, "E004"),
            ({"CSRF_TRUSTED_ORIGINS": []}, "E004"),
            ({"EMAIL_HOST": "", "EMAIL_HOST_PASSWORD": "confidential"}, "E005"),
            ({"EMAIL_USE_SSL": True}, "E005"),
            ({"STORAGE_PRIVATE_ROOT": self.root / "missing"}, "E006"),
        )
        for overrides, code in cases:
            with self.subTest(code=code), self.settings(**overrides):
                with self.assertRaisesMessage(CommandError, f"stratmonitor.{code}") as error:
                    call_command("preflight")
                self.assertNotIn("secret@", str(error.exception))
                self.assertNotIn("confidential", str(error.exception))
        self.root.chmod(0o755)
        with patch.dict(settings.DATABASES, {"default": {"ENGINE": "django.db.backends.sqlite3"}}):
            with self.assertRaises(CommandError) as error:
                call_command("preflight")
            self.assertIn("stratmonitor.E003", str(error.exception))
            self.assertIn("stratmonitor.E006", str(error.exception))


@override_settings(SESSION_COOKIE_AGE=300, SESSION_IDLE_TIMEOUT=60)
class SessionLifetimeTests(TestCase):
    def setUp(self):
        self.user = make_user(role=Role.DSK)
        self.now = timezone.now()
        with patch("apps.accounts.credentials.timezone.now", return_value=self.now):
            self.client.force_login(self.user)

    def get_after(self, seconds, page="accounts:profile", args=None):
        with patch("apps.core.middleware.timezone.now", return_value=self.now + timedelta(seconds=seconds)):
            return self.client.get(reverse(page, args=args))

    def test_slides_idle_but_expires_at_absolute_limit(self):
        for seconds in (50, 100, 150, 200, 250, 275):
            self.assertEqual(self.get_after(seconds).status_code, 200)
        self.assertEqual(self.get_after(300).status_code, 302)

    def test_idle_expiry_and_background_requests_do_not_count_as_activity(self):
        event = make_event()
        self.assertEqual(self.get_after(45, "plan:chat:updates", args=[event.pk]).status_code, 200)
        self.assertEqual(self.get_after(50, "healthz").status_code, 200)
        self.assertEqual(self.get_after(60).status_code, 302)
