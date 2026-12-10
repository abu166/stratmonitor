from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier
from urllib.parse import urlsplit

from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.test import TransactionTestCase, override_settings

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.core.enums import AuditAction, Role
from apps.core.tests.factories import make_user


@override_settings(PUBLIC_BASE_URL="https://monitor.example.kz")
class BootstrapAdminTests(TransactionTestCase):
    def test_printed_link_works_once_and_account_is_audited(self):
        output = StringIO()
        call_command("bootstrap_admin", email="  ADMIN@EXAMPLE.KZ ", name="Администратор", stdout=output)
        user = User.objects.get()
        self.assertEqual((user.email, user.role, user.get_full_name()), ("admin@example.kz", Role.ADMIN, "Администратор"))
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.has_usable_password())
        logs = AuditLog.objects.filter(subject_id=str(user.pk))
        self.assertCountEqual(logs.values_list("action", flat=True), [AuditAction.CREATE, AuditAction.PASSWORD_LINK])
        self.assertFalse(mail.outbox)
        link = urlsplit(output.getvalue().strip())
        self.assertEqual((link.scheme, link.netloc), ("https", "monitor.example.kz"))
        form = self.client.get(link.path)
        self.assertEqual(form.status_code, 302)
        self.assertEqual(self.client.post(form.url, {
            "new_password1": "University5024", "new_password2": "University5024",
        }).status_code, 302)
        user.refresh_from_db()
        self.assertTrue(user.check_password("University5024"))
        self.assertContains(self.client.get(link.path), "она уже использована")

    def test_refuses_existing_admin_duplicate_email_invalid_email_and_missing_url(self):
        user = make_user(email="old@example.kz", role=Role.ADMIN, is_active=False)
        with self.assertRaisesMessage(CommandError, "уже существует"):
            call_command("bootstrap_admin", email="OLD@example.kz")
        with self.assertRaises(CommandError):
            call_command("bootstrap_admin", email="bad")
        with self.settings(PUBLIC_BASE_URL=""), self.assertRaisesMessage(CommandError, "PUBLIC_BASE_URL"):
            call_command("bootstrap_admin", email="new@example.kz")
        user.is_active = True
        user.save(update_fields=["is_active"])
        with self.assertRaisesMessage(CommandError, "Активный администратор"):
            call_command("bootstrap_admin", email="new@example.kz")
        self.assertEqual(User.objects.count(), 1)

    def test_can_queue_instead_of_printing_a_link(self):
        output = StringIO()
        call_command("bootstrap_admin", email="admin@example.kz", send_email=True, stdout=output)
        self.assertNotIn("/set-password/", output.getvalue())
        message, = mail.outbox
        self.assertIn("https://monitor.example.kz/accounts/set-password/", message.body)
        self.assertIn("https://monitor.example.kz/accounts/set-password/", message.alternatives[0].content)

    def test_concurrent_invocations_with_different_emails_create_one_admin(self):
        barrier = Barrier(2)

        def invoke(email):
            try:
                barrier.wait(timeout=5)
                call_command("bootstrap_admin", email=email, stdout=StringIO())
                return True
            except CommandError:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(invoke, ["one@example.kz", "two@example.kz"]))
        self.assertCountEqual(outcomes, [True, False])
        self.assertEqual(User.objects.filter(role=Role.ADMIN).count(), 1)
