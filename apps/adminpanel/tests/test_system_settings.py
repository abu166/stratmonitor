from decimal import Decimal

from django.conf import settings
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.core.tests.form_client import FormClient
from apps.audit.models import AuditLog
from apps.core.enums import ExecutionStatus, ReportState, Role
from apps.core.models import SystemSettings
from apps.core.tests.factories import make_assignee, make_current_period, make_event, make_report, make_user
from apps.notifications.services import notify


class SystemSettingsTests(TestCase):
    client_class = FormClient

    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user(role=Role.ADMIN)
        cls.dsk = make_user(role=Role.DSK)
        cls.period = make_current_period()
        cls.event = make_event(created_by=cls.dsk)
        cls.user = make_user(role=Role.OFFICIAL)
        make_assignee(cls.event, cls.user)

    def setUp(self):
        self.url = reverse("adminpanel:settings")
        self.client.force_login(self.admin)
        self.payload = {"organization_name": "Университет «Орбита»", "partial_weight": "0,75", "max_upload_mb": 1}

    def test_admin_settings_defaults_permissions_validation_and_audit(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Системные настройки")
        self.assertContains(response, 'value="0,5"')
        self.assertContains(response, f'value="{settings.STRATMONITOR["max_upload_mb"]}"')
        self.assertFalse(SystemSettings.objects.exists())
        response = self.client.post(self.url, self.payload | {"partial_weight": "1,5",
                                    "max_upload_mb": settings.STRATMONITOR["max_upload_mb"] + 1})
        self.assertContains(response, 'id="id_partial_weight_error"')
        self.assertContains(response, 'id="id_max_upload_mb_error"')
        self.assertFalse(SystemSettings.objects.exists())
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        self.assertContains(csrf.get(self.url), 'name="csrfmiddlewaretoken"')
        self.assertEqual(csrf.post(self.url, self.payload).status_code, 403)
        response = self.client.post(self.url, self.payload | {"SECRET_KEY": "ignored"}, follow=True)
        self.assertContains(response, "Системные настройки сохранены.")
        self.assertContains(response, self.payload["organization_name"])
        record = SystemSettings.objects.get()
        self.assertEqual((record.partial_weight, record.mail_optional_default, record.max_upload_mb),
                         (Decimal("0.75"), False, 1))
        audit = AuditLog.objects.get(subject_type="systemsettings")
        self.assertEqual(audit.user, self.admin)
        self.assertNotIn("SECRET_KEY", audit.changes)
        response = self.client.get(reverse("adminpanel:audit"))
        self.assertContains(response, "Название организации")
        self.assertContains(response, "Необязательные письма по умолчанию")
        self.assertContains(response, self.payload["organization_name"])
        for user in (self.dsk, make_user(is_superuser=True)):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url).status_code, 403)
            self.assertEqual(self.client.post(self.url, self.payload).status_code, 403)

    def test_saved_settings_apply_to_dashboard_uploads_and_mail_preference(self):
        report = make_report(self.event, self.period, state=ReportState.ACCEPTED, execution_status=ExecutionStatus.PARTIAL)
        self.assertEqual(self.client.post(self.url, self.payload).status_code, 302)
        self.client.force_login(self.dsk)
        dashboard = self.client.get(reverse("home"), {"period": self.period.pk})
        self.assertContains(dashboard, "75 %")
        self.assertContains(dashboard, self.payload["organization_name"])
        report.state = ReportState.DRAFT
        report.save(update_fields=["state"])
        draft = reverse("plan:reports:draft", args=[self.event.pk, self.period.pk])
        oversized = SimpleUploadedFile("Отчёт.pdf", b"%PDF-" + b" " * 1024**2)
        response = self.client.post(draft, {"attachments": oversized})
        self.assertContains(response, "Загрузите непустой файл размером до 1 МБ.")
        self.assertFalse(report.attachments.exists())

        profile = reverse("accounts:profile")
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get(profile), 'id="id_mail_optional" checked')
        with self.captureOnCommitCallbacks(execute=True):
            notify([self.user], "Optional", self.event, "Необязательное письмо.", mail=True)
            notify([self.user], "Mandatory", self.event, "Обязательное письмо.", mail=True, mandatory=True)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Обязательное письмо.", mail.outbox[0].body)
        self.assertEqual(self.client.post(profile, {
            "mail_optional": "on", "revision": self.client.get(profile).context["form"]["revision"].value(),
        }).status_code, 302)
        with self.captureOnCommitCallbacks(execute=True):
            notify([self.user], "Optional", self.event, "Необязательное письмо.", mail=True)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn("Необязательное письмо.", mail.outbox[-1].body)

    @override_settings(STRATMONITOR=settings.STRATMONITOR | {"max_upload_mb": 2})
    def test_older_saved_limit_is_capped_when_configuration_limit_decreases(self):
        self.assertEqual(self.client.post(self.url, self.payload | {"max_upload_mb": 2}).status_code, 302)
        with self.settings(STRATMONITOR=settings.STRATMONITOR | {"max_upload_mb": 1}):
            response = self.client.get(self.url)
            self.assertEqual(response.context["form"]["max_upload_mb"].value(), 1)
            self.client.force_login(self.dsk)
            upload = SimpleUploadedFile("Отчёт.pdf", b"%PDF-" + b" " * 1024**2)
            response = self.client.post(reverse("plan:reports:draft", args=[self.event.pk, self.period.pk]),
                                        {"attachments": upload})
            self.assertContains(response, "Загрузите непустой файл размером до 1 МБ.")
