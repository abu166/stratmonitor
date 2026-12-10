from urllib.parse import urlsplit
from unittest.mock import patch

from django.contrib.sessions.models import Session
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.accounts.credentials import SESSION_CREDENTIAL_VERSION, credential_token_generator
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.core.enums import Role
from apps.core.jobs import Job, run_job
from apps.core.models import RateLimitBucket
from apps.core.tests.factories import make_user


class AuthenticationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user(email="ivan.petrov@university.test", password="Университет2026")
        cls.admin = make_user(role=Role.ADMIN)

    def setUp(self):
        self.login_url = reverse("accounts:login")

    def test_login_rotates_session_and_audits(self):
        session = self.client.session
        session["before"] = "данные сессии"
        session.save()
        old_key = session.session_key
        response = self.client.post(
            self.login_url, {"username": " IVAN.PETROV@university.test ", "password": "Университет2026"},
            REMOTE_ADDR="192.0.2.1", HTTP_USER_AGENT="Проверка входа",
        )
        self.assertRedirects(response, reverse("home"))
        self.assertNotEqual(old_key, self.client.session.session_key)
        self.assertFalse(Session.objects.filter(session_key=old_key).exists())
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.last_login_at)
        self.assertEqual(self.client.session[SESSION_CREDENTIAL_VERSION], self.user.credential_version)
        log = AuditLog.objects.get(action="login", user=self.user)
        self.assertEqual(log.ip, "192.0.2.1")
        self.assertEqual(log.user_agent, "Проверка входа")
        self.assertEqual(log.subject_id, str(self.user.pk))

    def test_login_limits_ip_before_allocating_email_buckets(self):
        for number in range(5):
            response = self.client.post(self.login_url, {
                "username": f"user{number}@university.test", "password": "ошибка",
            })
            self.assertContains(response, "Неверная электронная почта или пароль.")
        self.assertEqual(RateLimitBucket.objects.count(), 6)
        response = Client().post(self.login_url, {"username": self.user.email, "password": "Университет2026"})
        self.assertContains(response, "Слишком много запросов", status_code=429)
        self.assertGreater(int(response["Retry-After"]), 0)
        self.assertEqual(RateLimitBucket.objects.count(), 6)
        self.assertEqual(self.client.post(
            self.login_url, {"username": self.user.email, "password": "Университет2026"}, REMOTE_ADDR="192.0.2.2",
        ).status_code, 302)

    @override_settings(CACHES={"default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "quota-flood", "OPTIONS": {"MAX_ENTRIES": 4},
    }})
    def test_unique_login_buckets_do_not_evict_another_live_quota(self):
        self.client.force_login(self.admin)
        url = reverse("adminpanel:password_link", args=[self.user.pk])
        for _ in range(5):
            self.assertEqual(self.client.post(url).status_code, 302)
        attacker = Client()
        for number in range(1, 13):
            self.assertEqual(attacker.post(self.login_url, {
                "username": f"user{number}@university.test", "password": "ошибка",
            }, REMOTE_ADDR=f"192.0.2.{number}").status_code, 200)
        self.assertContains(self.client.post(url), "Слишком много запросов", status_code=429)
        self.assertEqual(Job.objects.filter(name="send_password_link").count(), 5)

    def test_profile_and_post_only_logout(self):
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("accounts:profile")), self.user.email)
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        self.assertRedirects(self.client.post(reverse("accounts:logout")), self.login_url)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_admin_provisions_first_password_with_one_use_link(self):
        self.client.force_login(self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("adminpanel:users_create"), {
                "email": "olga.smirnova@university.test", "first_name": "Ольга", "last_name": "Смирнова",
                "role": Role.STAFF, "is_active": "on", "is_superuser": "on", "password": "Пароль12345",
            })
        self.assertRedirects(response, reverse("adminpanel:users"))
        user = User.objects.get(email="olga.smirnova@university.test")
        self.assertFalse(user.has_usable_password())
        self.assertFalse(user.is_superuser)
        self.assertEqual(mail.outbox[0].to, [user.email])
        self.assertIn("Установить пароль", mail.outbox[0].subject)
        self.assertIn(">Установить пароль</a>", mail.outbox[0].alternatives[0].content)
        url = next(line.split()[-1] for line in mail.outbox[0].body.splitlines() if "/set-password/" in line)
        client = Client()
        response = client.get(urlsplit(url).path)
        self.assertNotIn(urlsplit(url).path, response.url)
        form_url = response.url
        for password in ("Буквы123", "Бездобавленияцифр", "123456789012"):
            response = client.post(form_url, {"new_password1": password, "new_password2": password})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["form"].errors)
        response = client.post(form_url, {"new_password1": "Наука20261234", "new_password2": "Наука20261234"})
        self.assertRedirects(response, reverse("accounts:password_done"))
        user.refresh_from_db()
        self.assertTrue(user.check_password("Наука20261234"))
        self.assertFalse(client.get(urlsplit(url).path).context["validlink"])
        self.assertTrue(AuditLog.objects.filter(action="password_set", user=user, subject_id=str(user.pk)).exists())

    @override_settings(JOBS_EAGER=False)
    def test_password_link_worker_resolves_current_address(self):
        self.client.force_login(self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("adminpanel:password_link", args=[self.user.pk]))
        self.assertEqual(response.status_code, 302)
        job = Job.objects.get()
        self.user.refresh_from_db()
        self.assertEqual(job.payload, {"user_id": self.user.pk, "credential_version": self.user.credential_version})
        self.user.email = "updated-address@university.test"
        self.user.save(update_fields=["email"])
        run_job(job.pk)
        self.assertEqual([message.to for message in mail.outbox], [[self.user.email]])

    def test_inactive_password_link_is_rejected(self):
        self.user.is_active = False
        self.user.save()
        url = reverse("accounts:set_password", args=[
            urlsafe_base64_encode(force_bytes(self.user.pk)), credential_token_generator.make_token(self.user),
        ])
        self.assertFalse(self.client.get(url).context["validlink"])

    def test_successful_password_link_redemption_is_audited(self):
        url = reverse("accounts:set_password", args=[
            urlsafe_base64_encode(force_bytes(self.user.pk)), credential_token_generator.make_token(self.user),
        ])
        form_url = self.client.get(url).url
        data = {"new_password1": "Новыйпароль2026", "new_password2": "Новыйпароль2026"}
        self.client.post(form_url, data | {"new_password2": "несовпадение"})
        self.assertFalse(AuditLog.objects.filter(action="password_set").exists())
        response = self.client.post(form_url, data, REMOTE_ADDR="192.0.2.33", HTTP_USER_AGENT="Проверка пароля")
        self.assertRedirects(response, reverse("accounts:password_done"))
        log = AuditLog.objects.get(action="password_set", user=self.user)
        self.assertEqual((log.subject_id, log.ip, log.user_agent), (str(self.user.pk), "192.0.2.33", "Проверка пароля"))
        self.assertEqual(log.changes, {})

    def test_password_request_and_confirmation_are_throttled(self):
        self.client.force_login(self.admin)
        request_url = reverse("adminpanel:password_link", args=[self.user.pk])
        for _ in range(5):
            self.assertEqual(self.client.post(request_url).status_code, 302)
        self.assertContains(self.client.post(request_url), "Слишком много запросов", status_code=429)

        client = Client()
        self.user.refresh_from_db()
        token_url = reverse("accounts:set_password", args=[
            urlsafe_base64_encode(force_bytes(self.user.pk)), credential_token_generator.make_token(self.user),
        ])
        form_url = client.get(token_url).url
        for _ in range(5):
            self.assertEqual(client.post(form_url, {"new_password1": "слабый"}).status_code, 200)
        self.assertContains(client.post(form_url), "Слишком много запросов", status_code=429)
        self.assertEqual(client.get(form_url).status_code, 200)

    def test_password_link_job_and_audit_are_visible_before_commit_but_eager_delivery_waits(self):
        self.client.force_login(self.admin)
        url = reverse("adminpanel:password_link", args=[self.user.pk])
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(url).status_code, 302)
            job = Job.objects.get(name="send_password_link")
            self.assertEqual(job.status, "queued")
            self.assertTrue(AuditLog.objects.filter(action="password_link", subject_id=str(self.user.pk)).exists())
            self.assertFalse(mail.outbox)
        self.assertEqual([message.to for message in mail.outbox], [[self.user.email]])

    def test_failed_password_link_audit_rolls_back_job_and_credential_version(self):
        self.client.force_login(self.admin)
        url = reverse("adminpanel:password_link", args=[self.user.pk])
        with patch("apps.adminpanel.services.AuditLogger.record", side_effect=RuntimeError("audit failure")):
            with self.captureOnCommitCallbacks(execute=True) as callbacks, self.assertRaisesMessage(RuntimeError, "audit failure"):
                self.client.post(url)
        self.assertEqual(callbacks, [])
        self.assertFalse(Job.objects.exists())
        self.assertFalse(mail.outbox)
        self.assertEqual(User.objects.get(pk=self.user.pk).credential_version, self.user.credential_version)
