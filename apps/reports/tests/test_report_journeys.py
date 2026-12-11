from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from apps.core.enums import ExecutionStatus, ReportState, Role, TargetType
from apps.core.tests.factories import (
    make_assignee, make_attachment, make_current_period, make_department, make_direction, make_event, make_report, make_user,
)
from apps.core.tests.form_client import FormClient
from apps.plan.navigation import card_url

from .test_views import pdf


class ReportJourneyTests(TestCase):
    client_class = FormClient

    @classmethod
    def setUpTestData(cls):
        cls.department = make_department()
        cls.staff = make_user(role=Role.STAFF, department=cls.department)
        cls.dsk = make_user(role=Role.DSK)
        cls.event = make_event(title="Проверка методических материалов", target_type=TargetType.AMOUNT, target_value=25)
        cls.period = make_current_period()
        make_assignee(cls.event, cls.department, responsible_user=cls.staff)

    def setUp(self):
        self.enterContext(self.settings(STORAGE_PRIVATE_ROOT=Path(self.enterContext(TemporaryDirectory()))))
        self.client.force_login(self.staff)

    def url(self, action, **query):
        return reverse(f"plan:reports:{action}", args=[self.event.pk, self.period.pk], query=query)

    def test_invalid_report_keeps_valid_files_and_can_be_submitted_from_tasks(self):
        origin = reverse("plan:tasks")
        report_card = card_url(self.event.pk, self.period.pk, origin=origin)
        self.assertContains(self.client.get(report_card), f'name="from" value="{origin}"', count=2)
        bad = SimpleUploadedFile("Повреждён.pdf", b"Invalid")
        response = self.client.post(self.url("submit"), {
            "from": origin, "actual_value": "ошибка", "executor_comment": "Сведения", "attachments": [pdf(), bad],
        })
        self.assertContains(response, f'class="back-link" href="{origin}">← Мои задачи')
        self.assertContains(response, f'name="from" value="{origin}"', count=2)
        self.assertContains(response, "Повреждён.pdf")
        self.assertContains(response, 'data-error-summary')
        self.assertContains(response, 'href="#id_actual_value"')
        self.assertContains(response, "После отправки редактирование станет доступно")
        report = self.event.reports.get()
        self.assertEqual(report.state, ReportState.DRAFT)
        self.assertEqual(report.executor_comment, "")
        attachment = report.attachments.get()
        self.assertContains(response, attachment.original_name)
        self.assertContains(response, reverse("plan:reports:download", args=[self.event.pk, attachment.pk]))
        confirm_url = reverse("plan:reports:confirm_attachment_delete", args=[self.event.pk, attachment.pk],
                              query={"source": "report", "period": self.period.pk, "from": origin})
        self.assertContains(response, f'href="{escape(confirm_url)}"')
        self.assertContains(response, "Удалить версию")
        self.assertEqual(int(response.context["draft_form"]["revision"].value()), report.revision)
        response = self.client.post(self.url("submit"), {
            "from": origin, "revision": report.revision, "actual_value": "15", "executor_comment": "Сведения",
        }, follow=True)
        self.assertRedirects(response, report_card)
        self.assertContains(response, "← Мои задачи")
        self.assertContains(response, attachment.original_name)
        self.assertNotContains(response, "Удалить версию")
        self.client.force_login(self.dsk)
        dsk_card = self.client.get(report_card)
        self.assertContains(dsk_card, self.staff.get_full_name())
        self.assertContains(dsk_card, attachment.original_name)
        self.assertContains(dsk_card, self.event.title + " · Отчёт")
        self.assertNotContains(dsk_card, 'id="None"')

    def test_conflict_compares_values_then_transfers_to_new_draft_revision(self):
        origin = reverse("plan:tasks", query={"action_page": 2, "complete_page": 3})
        report = make_report(self.event, self.period, executor_comment="До начала")
        revision = report.revision
        report.executor_comment = "Актуальный комментарий"
        report.save(update_fields=["executor_comment"])
        response = self.client.post(self.url("submit"), {
            "from": origin, "revision": revision, "executor_comment": "Мой комментарий",
        })
        self.assertContains(response, f'name="from" value="{escape(origin)}"', count=2)
        for label in ("Актуальная версия", "Актуальный комментарий", "Мой комментарий", "Перенести мои изменения"):
            self.assertContains(response, label)
        self.assertEqual(self.event.reports.get().executor_comment, "Актуальный комментарий")
        response = self.client.post(self.url("draft"), {
            "from": origin, "revision": response.context["draft_form"]["revision"].value(),
            "executor_comment": "Мой комментарий",
        })
        self.assertRedirects(response, card_url(self.event.pk, self.period.pk, origin=origin))
        report.refresh_from_db()
        self.assertEqual((report.executor_comment, report.state), ("Мой комментарий", ReportState.DRAFT))

    def test_dsk_return_preserves_review_origin(self):
        origin = reverse("review")
        report = make_report(self.event, self.period, state=ReportState.SUBMITTED)
        self.client.force_login(self.dsk)
        report_card = card_url(self.event.pk, self.period.pk, origin=origin, fragment="review")
        self.assertContains(self.client.get(report_card), f'name="from" value="{origin}"', count=4)
        response = self.client.post(self.url("return"), {"from": origin, "return-comment": ""})
        self.assertContains(response, f'class="back-link" href="{origin}">← Проверка')
        self.assertContains(response, f'name="from" value="{origin}"', count=4)
        response = self.client.post(self.url("return"), {
            "from": origin, "return-comment": "Уточните подтверждающие документы",
        }, follow=True)
        self.assertRedirects(response, report_card)
        self.assertContains(response, f'class="back-link" href="{origin}">← Проверка')
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.RETURNED)

    def test_report_post_drops_origins_outside_the_navigation_allowlist(self):
        tasks = reverse("plan:tasks")
        report_card = card_url(self.event.pk, self.period.pk)
        for origin in (f"https://example.test{tasks}", f"//example.test{tasks}", f"http://testserver{tasks}", "/contacts/"):
            with self.subTest(origin=origin):
                response = self.client.post(self.url("draft", **{"from": tasks}), {"from": origin})
                self.assertRedirects(response, report_card)

    def test_review_queue_waiting_resubmission_files_and_feedback(self):
        today = timezone.localdate()
        submitted = timezone.now() - timedelta(days=3)
        report = make_report(
            self.event, self.period, state=ReportState.SUBMITTED, submitted_at=submitted,
            returned_at=submitted - timedelta(days=1), submitted_by=self.staff, submitted_deadline=today - timedelta(days=5),
        )
        other = make_event()
        second = make_report(other, self.period, state=ReportState.SUBMITTED, submitted_at=timezone.now())
        make_attachment(report, uploaded_by=self.staff)
        make_attachment(report, original_name="Удалённый.pdf", uploaded_by=self.staff, deleted_at=timezone.now())
        self.client.force_login(self.dsk)
        queue = self.client.get(reverse("review"))
        self.assertEqual(list(queue.context["page"]), [report, second])
        self.assertEqual([row.file_count for row in queue.context["page"]], [1, 0])
        for label in ("Повторно", "3 дня", "Сдан с опозданием", "Подтверждающие документы"):
            self.assertContains(queue, label)
        self.assertContains(self.client.get(reverse("review"), {"direction": make_direction().pk}),
                            "По выбранным фильтрам отчётов нет")
        invalid = self.client.post(self.url("status"), {"status-status": "invalid"})
        self.assertContains(invalid, 'aria-describedby="status-guidance id_status-status_error"')
        self.assertContains(invalid, 'id="id_status-status_error"')
        self.assertContains(self.client.post(self.url("status"), {
            "status-status": ExecutionStatus.PARTIAL, "status-comment": "Есть подтверждение",
        }, follow=True), "Статус исполнения присвоен.")
        self.assertContains(self.client.post(reverse("plan:reports:return", args=[other.pk, self.period.pk]), {
            "return-comment": "Исправьте пояснение",
        }, follow=True), "Отчёт возвращён.")
        deadline = self.period.submission_deadline + timedelta(days=1)
        self.assertContains(self.client.post(self.url("deadline"), {"deadline": deadline}, follow=True),
                            f"Новый срок сдачи — {deadline:%d.%m.%Y}.")

    def test_oversize_html_links_back_to_period_and_origin(self):
        origin = reverse("plan:tasks")
        url = self.url("submit", **{"from": origin})
        target = card_url(self.event.pk, self.period.pk, origin=origin)
        with self.settings(STRATMONITOR={"upload_total_mb": 1}, DATA_UPLOAD_MAX_MEMORY_SIZE=1024):
            response = self.client.post(url, {"attachments": SimpleUploadedFile("big.pdf", b"x" * (1024**2 + 2048))})
            self.assertContains(response, f'href="{target.replace("&", "&amp;")}"', status_code=413)
            response = self.client.get(reverse("upload_too_large"), HTTP_X_UPLOAD_SOURCE=url)
            self.assertContains(response, f'href="{target.replace("&", "&amp;")}"', status_code=413)
        self.assertFalse(self.event.reports.exists())
