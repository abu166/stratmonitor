from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.enums import ExecutionStatus, ReportState, Role
from apps.core.tests.factories import (
    make_assignee, make_current_period, make_department, make_event, make_observer, make_period, make_report, make_user,
)
from apps.reports.models import Attachment, EventReport


def pdf(name="Отчёт.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4\n%%EOF\n", content_type="application/pdf")


class ReportViewsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.department = make_department()
        cls.head = make_user(role=Role.DEPT_HEAD, department=cls.department)
        cls.responsible = make_user(department=cls.department)
        cls.other_staff = make_user(department=cls.department, is_superuser=True)
        cls.outsider = make_user(department=make_department())
        cls.official = make_user(role=Role.OFFICIAL)
        cls.observer = make_user()
        cls.leader = make_user(role=Role.LEADERSHIP)
        cls.admin = make_user(role=Role.ADMIN)
        cls.event = make_event()
        cls.period = make_current_period()
        cls.dsk = cls.event.created_by
        make_assignee(cls.event, cls.department, responsible_user=cls.responsible)
        make_assignee(cls.event, cls.official)
        make_observer(cls.event, cls.observer)

    def setUp(self):
        cache.clear()
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=self.root))

    def route(self, action, *, event=None, pk=None):
        return reverse(f"plan:reports:{action}", args=[(event or self.event).pk, pk or self.period.pk])

    def card(self, **params):
        return reverse("plan:detail", args=[self.event.pk], query=params)

    def test_only_dsk_can_post_status_for_visible_event(self):
        report = make_report(self.event, self.period, state=ReportState.SUBMITTED, submitted_at=timezone.now())
        for user in (self.responsible, self.other_staff, self.head, self.official, self.leader, self.observer, self.admin):
            with self.subTest(role=user.role):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.card()).status_code, 200)
                self.assertEqual(self.client.post(self.route("status"), {"status": ExecutionStatus.DONE}).status_code, 403)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(self.route("status"), {"status": ExecutionStatus.DONE}).status_code, 404)
        self.client.force_login(self.dsk)
        response = self.client.get(self.card())
        self.assertContains(response, "ЧАСТИЧНО ИСПОЛНЕНО")
        response = self.client.post(self.route("status"), {"status": ExecutionStatus.PARTIAL})
        self.assertContains(response, "Для выбранного статуса укажите комментарий.")
        self.assertEqual(self.client.post(self.route("status"), {"status": ExecutionStatus.DONE}).status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.ACCEPTED)
        self.assertContains(self.client.get(self.card(tab="history")), "ИСПОЛНЕНО")
        self.assertContains(self.client.get(self.card(tab="journal")), "Присвоение статуса")

    def test_editor_routes_and_server_controlled_fields(self):
        for user in (self.other_staff, self.observer, self.leader, self.admin, self.outsider):
            with self.subTest(role=user.role):
                self.client.force_login(user)
                expected = 404 if user == self.outsider else 403
                self.assertEqual(self.client.post(self.route("draft"), {"actual_binary": "yes"}).status_code, expected)
                self.assertEqual(self.client.post(self.route("submit"), {"actual_binary": "yes"}).status_code, expected)
        self.assertFalse(EventReport.objects.exists())
        for user in (self.responsible, self.head, self.official, self.dsk):
            self.client.force_login(user)
            self.assertContains(self.client.get(self.card()), "Сохранить черновик")
            response = self.client.post(self.route("draft"), {
                "actual_binary": "no", "execution_status": ExecutionStatus.DONE, "state": ReportState.ACCEPTED,
                "actual_value": 100, "event": 0, "submitted_by": user.pk,
            })
            self.assertEqual(response.status_code, 302)
        report = EventReport.objects.get()
        self.assertFalse(report.actual_binary)
        self.assertIsNone(report.actual_value)
        self.assertIsNone(report.execution_status)
        self.assertIsNone(report.submitted_by)
        self.assertEqual(report.state, ReportState.DRAFT)
        self.client.force_login(self.observer)
        response = self.client.get(self.card())
        self.assertContains(response, "<dd>Нет</dd>", html=True)
        self.assertNotContains(response, "Сохранить черновик")

    def test_review_routes_and_russian_invalid_transition_message(self):
        self.client.force_login(self.dsk)
        self.assertContains(self.client.post(self.route("return"), {"comment": "Уточните"}, follow=True), "Сначала заполните отчёт.")
        response = self.client.post(self.route("deadline"), {"deadline": self.period.submission_deadline.isoformat()})
        self.assertEqual(response.status_code, 302)
        report = EventReport.objects.get()
        self.assertEqual(report.deadline_override, self.period.submission_deadline)
        self.client.post(self.route("submit"), {"actual_binary": "yes"})
        self.assertContains(self.client.post(self.route("return"), {"comment": ""}), "Обязательное поле.")
        self.assertEqual(self.client.post(self.route("return"), {"comment": "Уточните"}).status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.RETURNED)
        self.client.post(self.route("submit"), {"actual_binary": "yes"})
        self.client.post(self.route("status"), {"status": ExecutionStatus.DONE})
        self.assertEqual(self.client.post(self.route("reopen")).status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.DRAFT)

    def test_closed_period_rejects_submission_without_saving_files(self):
        self.period.closed_at = timezone.now()
        self.period.save(update_fields=["closed_at"])
        self.client.force_login(self.responsible)
        response = self.client.post(self.route("submit"), {"actual_binary": "yes", "attachments": [pdf()]}, follow=True)
        self.assertContains(response, "Отчётный период закрыт.", status_code=403)
        self.assertFalse(EventReport.objects.exists())
        self.assertFalse(list(self.root.rglob("*.pdf")))

    def test_before_open_rolls_back_draft_and_evidence(self):
        self.period.submission_opens_on = timezone.localdate() + timedelta(days=1)
        self.period.save(update_fields=["submission_opens_on"])
        self.client.force_login(self.responsible)
        response = self.client.post(self.route("submit"), {"actual_binary": "yes", "attachments": [pdf()]}, follow=True)
        self.assertContains(response, "Приём отчётов за этот период ещё не начался.", status_code=403)
        self.assertFalse(Attachment.objects.exists())
        self.assertFalse(list(self.root.rglob("*.pdf")))

    def test_upload_validation_and_throttle_count_files(self):
        self.client.force_login(self.responsible)
        for index, name in enumerate(("a.php", "a.html", "a.svg", "a.exe", "a.pdf")):
            upload = SimpleUploadedFile(name, b"text", content_type="text/plain")
            response = self.client.post(self.route("draft"), {"attachments": [upload]})
            self.assertContains(response, "не разрешены" if index < 4 else "Содержимое файла не соответствует")
        self.assertFalse(Attachment.objects.exists())
        response = self.client.post(self.route("draft"), {"attachments": [pdf() for _ in range(26)]})
        self.assertContains(response, "Слишком много запросов", status_code=429)
        self.assertEqual(self.client.post(self.route("draft"), {"attachments": [pdf(), pdf("Протокол.pdf")]}).status_code, 302)
        self.assertEqual(Attachment.objects.count(), 2)

    def test_download_versioning_csrf_and_delete_state(self):
        self.client.force_login(self.responsible)
        self.client.post(self.route("draft"), {"attachments": [pdf(), pdf()]})
        older, newer = Attachment.objects.order_by("version")
        self.assertEqual(newer.previous_id, older.pk)
        self.assertEqual(newer.version, 2)
        download = self.route("download", pk=newer.pk)
        delete = self.route("delete_attachment", pk=newer.pk)
        response = self.client.get(download)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn("attachment;", response["Content-Disposition"])
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.4\n%%EOF\n")
        self.assertContains(self.client.get(self.card(tab="documents")), "Версия 2")
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.responsible)
        self.assertEqual(csrf_client.post(delete).status_code, 403)
        self.assertEqual(self.client.get(delete).status_code, 405)
        self.assertEqual(self.client.post(delete).status_code, 302)
        self.assertEqual(self.client.get(download).status_code, 404)
        self.client.post(self.route("draft"), {"attachments": [pdf()]})
        newest = Attachment.objects.latest("version")
        self.assertEqual((newest.version, newest.previous_id), (3, newer.pk))
        self.client.post(self.route("submit"), {})
        self.assertEqual(self.client.post(self.route("delete_attachment", pk=newest.pk)).status_code, 403)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.route("download", pk=newest.pk)).status_code, 404)
        self.client.force_login(self.dsk)
        self.assertEqual(self.client.get(self.route("download", event=make_event(), pk=newest.pk)).status_code, 404)

    def test_review_queue_filters_and_order(self):
        earlier = timezone.now() - timedelta(hours=1)
        current = make_report(self.event, self.period, state=ReportState.SUBMITTED, submitted_at=timezone.now())
        another_event = make_event()
        old_period = make_period(year=self.period.year - 1)
        older = make_report(another_event, old_period, state=ReportState.SUBMITTED, submitted_at=earlier)
        make_report(another_event, self.period, state=ReportState.RETURNED)
        self.client.force_login(self.responsible)
        self.assertEqual(self.client.get(reverse("review")).status_code, 403)
        self.client.force_login(self.dsk)
        response = self.client.get(reverse("review"))
        self.assertEqual(list(response.context["page"]), [older, current])
        for params in ({"department": self.department.pk}, {"direction": self.event.direction_id}, {"period": self.period.pk}):
            response = self.client.get(reverse("review"), params)
            self.assertEqual(list(response.context["page"]), [current])
            self.assertContains(response, "#review")

    def test_submitted_report_forbids_draft_and_submit_with_russian_response(self):
        self.client.force_login(self.responsible)
        self.client.post(self.route("submit"), {"actual_binary": "yes"})
        for route in ("draft", "submit"):
            response = self.client.post(self.route(route), {"actual_binary": "no"})
            self.assertContains(response, "Этот отчёт сейчас недоступен для редактирования.", status_code=403)
        self.assertTrue(EventReport.objects.get().actual_binary)
