from hashlib import sha256
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.sessions.models import Session
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.core.tests.form_client import FormClient
from apps.accounts.credentials import SESSION_CREDENTIAL_VERSION, credential_token_generator
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.core.enums import Role
from apps.core.jobs import Job, run_job
from apps.core.models import RateLimitBucket
from apps.core.tests.factories import make_user


class AuthenticationTests(TestCase):
    client_class = FormClient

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
        self.assertEqual(self.client.session["before"], "данные сессии")
        self.assertFalse(Session.objects.filter(session_key=old_key).exists())
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.last_login_at)
        self.assertEqual(self.client.session[SESSION_CREDENTIAL_VERSION], self.user.credential_version)
        log = AuditLog.objects.get(action="login", user=self.user)
        self.assertEqual(log.ip, "192.0.2.1")
        self.assertEqual(log.user_agent, "Проверка входа")
        self.assertEqual(log.subject_id, str(self.user.pk))

    def test_thirty_users_can_log_in_from_the_same_ip_within_a_minute(self):
        self.enterContext(patch("apps.core.ratelimit.time", return_value=1_800_000_000))
        for _ in range(30):
            user = make_user(password="Университет2026")
            client = Client(REMOTE_ADDR="192.0.2.1")
            response = client.post(self.login_url, {"username": user.email, "password": "Университет2026"})
            self.assertEqual(response.status_code, 302)
            self.assertEqual(client.session["_auth_user_id"], str(user.pk))
        self.assertFalse(RateLimitBucket.objects.exists())

    def test_five_failures_block_only_the_email_ip_pair(self):
        self.enterContext(patch("apps.core.ratelimit.time", return_value=1_800_000_000))
        ip = "192.0.2.1"
        valid = {"username": self.user.email, "password": "Университет2026"}
        self.assertEqual(Client().post(self.login_url, valid, REMOTE_ADDR=ip).status_code, 302)
        for _ in range(5):
            invalid = {"username": f" {self.user.email.upper()} ", "password": "ошибка"}
            response = self.client.post(self.login_url, invalid, REMOTE_ADDR=ip)
            self.assertContains(response, "Неверная электронная почта или пароль.")
        blocked = self.client.post(self.login_url, valid, REMOTE_ADDR=ip)
        self.assertContains(blocked, "Слишком много запросов", status_code=429)
        self.assertGreater(int(blocked["Retry-After"]), 0)

        other_user = make_user(password="Университет2026")
        self.assertEqual(self.client.post(
            self.login_url, valid | {"username": other_user.email}, REMOTE_ADDR=ip,
        ).status_code, 302)
        self.assertEqual(Client().post(self.login_url, valid, REMOTE_ADDR="192.0.2.2").status_code, 302)

    @override_settings(LOGIN_IP_FAILURE_LIMIT=8)
    def test_login_limits_ip_before_allocating_more_email_buckets(self):
        self.enterContext(patch("apps.core.ratelimit.time", return_value=1_800_000_000))
        for number in range(8):
            response = self.client.post(self.login_url, {
                "username": f"user{number}@university.test", "password": "ошибка",
            })
            self.assertContains(response, "Неверная электронная почта или пароль.")
        self.assertEqual(RateLimitBucket.objects.count(), 9)
        response = self.client.post(self.login_url, {"username": "next@university.test", "password": "ошибка"})
        self.assertContains(response, "Слишком много запросов", status_code=429)
        self.assertGreater(int(response["Retry-After"]), 0)
        self.assertEqual(RateLimitBucket.objects.count(), 9)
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
        key = self.client.session.session_key
        self.assertTrue(Session.objects.filter(session_key=key).exists())
        self.assertRedirects(self.client.post(reverse("accounts:logout")), self.login_url)
        self.assertFalse(Session.objects.filter(session_key=key).exists())
        self.assertRedirects(self.client.get(reverse("accounts:profile")),
                             f"{self.login_url}?next={reverse('accounts:profile')}")

    def test_stale_profile_cannot_revert_either_preference(self):
        from apps.core.tests.state import STALE_REVISION

        self.client.force_login(self.user)
        url = reverse("accounts:profile")
        revision = self.client.get(url).context["form"]["revision"].value()
        self.assertRedirects(self.client.post(url, {
            "revision": revision, "mail_optional": "on", "show_mobile_in_contacts": "on",
        }), url)
        current = User.objects.get(pk=self.user.pk)
        response = self.client.post(url, {"revision": revision}, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"error": STALE_REVISION})
        self.user.refresh_from_db()
        self.assertTrue(self.user.mail_optional)
        self.assertTrue(self.user.show_mobile_in_contacts)
        self.assertEqual(self.user.revision, current.revision)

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
        password_hash = user.password
        for password in ("Буквы123", "Бездобавленияцифр", "123456789012"):
            response = client.post(form_url, {"new_password1": password, "new_password2": password})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["form"].errors)
            user.refresh_from_db()
            self.assertEqual(user.password, password_hash)
            self.assertNotIn("_auth_user_id", client.session)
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
        self.assertEqual(job.payload, {
            "user_id": self.user.pk, "credential_version": self.user.credential_version,
            "origin": "web", "actor_id": self.admin.pk,
        })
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
        from apps.core.tests.state import persisted_state

        before = persisted_state(User)
        self.assertContains(self.client.post(request_url), "Слишком много запросов", status_code=429)
        self.assertEqual(persisted_state(User), before)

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
        with (
            patch("apps.adminpanel.services.AuditLogger.record", side_effect=RuntimeError("audit failure")),
            self.captureOnCommitCallbacks(execute=True) as callbacks,
            self.assertRaisesMessage(RuntimeError, "audit failure"),
        ):
            self.client.post(url)
        self.assertEqual(callbacks, [])
        self.assertFalse(Job.objects.exists())
        self.assertFalse(mail.outbox)
        self.assertEqual(User.objects.get(pk=self.user.pk).credential_version, self.user.credential_version)

    @override_settings(JOBS_EAGER=False)
    def test_password_delivery_discards_deactivated_recipient(self):
        from apps.core.enums import JobStatus

        self.client.force_login(self.admin)
        url = reverse("adminpanel:password_link", args=[self.user.pk])
        self.assertEqual(self.client.post(url).status_code, 302)
        job = Job.objects.get(name="send_password_link")
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts, job.payload), (JobStatus.DONE, 1, {}))
        self.assertFalse(mail.outbox)

    @override_settings(JOBS_EAGER=False)
    def test_password_delivery_rechecks_web_issuer(self):
        for changes in ({"role": Role.DSK}, {"is_active": False}):
            with self.subTest(changes=changes):
                issuer = make_user(role=Role.ADMIN)
                self.client.force_login(issuer)
                self.assertEqual(self.client.post(reverse("adminpanel:password_link", args=[self.user.pk])).status_code, 302)
                job = Job.objects.latest("pk")
                self.assertEqual((job.payload["origin"], job.payload["actor_id"]), ("web", issuer.pk))
                User.objects.filter(pk=issuer.pk).update(**changes)
                run_job(job.pk)
                self.assertFalse(mail.outbox)

    @override_settings(PUBLIC_BASE_URL="")
    def test_missing_public_base_url_rolls_back_password_link_request(self):
        from apps.core.tests.state import persisted_state

        self.client.force_login(self.admin)
        before = persisted_state(User)
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.post(reverse("adminpanel:password_link", args=[self.user.pk]), follow=True)
        self.assertContains(response, "настройте PUBLIC_BASE_URL")
        self.assertEqual(callbacks, [])
        self.assertEqual(persisted_state(User), before)
        self.assertFalse(mail.outbox)

    def test_bad_credentials_and_expired_reset_preserve_password_and_session(self):
        from datetime import datetime, timedelta

        from django.conf import settings
        from django.contrib.auth import SESSION_KEY

        from apps.core.tests.state import persisted_state

        before = persisted_state(User)
        data = {"username": self.user.email, "password": "неверный пароль"}
        self.assertContains(self.client.post(self.login_url, data), "Неверная электронная почта или пароль.")
        self.assertNotIn(SESSION_KEY, self.client.session)
        now = datetime(2026, 9, 30, 19)
        with patch.object(credential_token_generator, "_now", return_value=now):
            token = credential_token_generator.make_token(self.user)
        url = reverse("accounts:set_password", args=[urlsafe_base64_encode(force_bytes(self.user.pk)), token])
        with patch.object(credential_token_generator, "_now", return_value=now + timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT + 1)):
            self.assertFalse(self.client.get(url).context["validlink"])
            data = {"new_password1": "НовыйПароль123", "new_password2": "НовыйПароль123"}
            self.assertFalse(self.client.post(url, data).context["validlink"])
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(persisted_state(User), before)

    def test_selected_client_ip_drives_login_throttle_and_audit(self):
        for trusted, real_ip, forwarded, remote, selected in (
            (False, "198.51.100.90", "198.51.100.91, 198.51.100.92", "192.0.2.91", "192.0.2.91"),
            (True, "2001:0db8::1", "", "127.0.0.1", "2001:db8::1"),
            (True, "", "198.51.100.90, 192.0.2.92", "127.0.0.1", "192.0.2.92"),
            (True, "invalid", "198.51.100.90, invalid", "192.0.2.93", "192.0.2.93"),
        ):
            with self.subTest(trusted=trusted, selected=selected), self.settings(TRUST_PROXY_CLIENT_IP=trusted):
                user = make_user()
                client = Client()
                headers = {"REMOTE_ADDR": remote, "HTTP_X_REAL_IP": real_ip, "HTTP_X_FORWARDED_FOR": forwarded}
                response = client.post(self.login_url, {"username": user.email, "password": "ошибка"}, **headers)
                self.assertContains(response, "Неверная электронная почта или пароль.")
                keys = [sha256(f"{action}:{identity}".encode()).hexdigest() for action, identity in (
                    ("login-ip-failures", selected), ("login-failures", (user.email, selected)),
                )]
                response = client.post(self.login_url, {"username": user.email, "password": "Университет2026"}, **headers)
                self.assertEqual(response.status_code, 302)
                buckets = RateLimitBucket.objects.filter(pk__in=keys)
                self.assertEqual([len(bucket.stamps) for bucket in buckets], [1, 1])
                self.assertEqual(AuditLog.objects.get(user=user, action="login").ip, selected)
