from datetime import UTC, datetime, timedelta
from decimal import Decimal
from email.message import Message
from hashlib import sha256
from functools import partial
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.tests.form_client import FormClient
from apps.core.enums import ExecutionStatus, ReportState, Role, TargetType
from apps.core.tests.factories import (
    make_assignee, make_attachment, make_department, make_event, make_observer, make_period, make_report, make_user,
)
from apps.core.tests.state import REPORT_ROWS, persisted_state
from apps.plan.visibility import assignment_types
from apps.reports.models import Attachment, EventReport, ReportingPeriod
from apps.reports.workflow import ReportWorkflow


def pdf(name="Отчёт.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4\n%%EOF\n", content_type="application/pdf")


class ReportViewsTests(TestCase):
    client_class = FormClient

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
        cls.period = make_period(half=2)
        cls.dsk = cls.event.created_by
        make_assignee(cls.event, cls.department, responsible_user=cls.responsible)
        make_assignee(cls.event, cls.official)
        make_observer(cls.event, cls.observer)

    def setUp(self):
        self.enterContext(patch("django.utils.timezone.now", return_value=datetime(2026, 12, 15, 12, tzinfo=UTC)))
        self.enterContext(patch("apps.reports.updates.ReportWorkflow", partial(ReportWorkflow, now=timezone.now)))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=self.root))

    def route(self, action, *, event=None, pk=None):
        return reverse(f"plan:reports:{action}", args=[(event or self.event).pk, pk or self.period.pk])

    def card(self, **params):
        return reverse("plan:detail", args=[self.event.pk], query=params)

    def test_only_dsk_can_post_status_for_visible_event(self):
        for user in (self.responsible, self.other_staff, self.head, self.official, self.leader, self.observer,
                     self.admin, self.outsider):
            with self.subTest(user=user.email):
                period = make_period(year=2000 + ReportingPeriod.objects.count())
                make_report(self.event, period, state=ReportState.SUBMITTED, submitted_at=timezone.now())
                before = persisted_state(*REPORT_ROWS, root=self.root)
                self.client.force_login(user)
                read_code, write_code = (404, 404) if user == self.outsider else (200, 403)
                self.assertEqual(self.client.get(self.card(period=period.pk)).status_code, read_code)
                with self.captureOnCommitCallbacks(execute=True) as callbacks:
                    response = self.client.post(self.route("status", pk=period.pk), {"status-status": ExecutionStatus.DONE})
                self.assertEqual(response.status_code, write_code)
                self.assertEqual(callbacks, [])
                self.assertEqual(persisted_state(*REPORT_ROWS, root=self.root), before)

        report = make_report(self.event, self.period, state=ReportState.SUBMITTED, submitted_at=timezone.now())
        self.client.force_login(self.dsk)
        self.assertContains(self.client.get(self.card()), "ЧАСТИЧНО ИСПОЛНЕНО")
        self.assertEqual(self.client.post(self.route("status"), {"status-status": ExecutionStatus.DONE}).status_code, 302)
        report.refresh_from_db()
        self.assertEqual((report.state, report.execution_status, report.status_set_by, report.status_set_at),
                         (ReportState.ACCEPTED, ExecutionStatus.DONE, self.dsk, timezone.now()))
        self.assertContains(self.client.get(self.card(tab="history")), "ИСПОЛНЕНО")
        self.assertContains(self.client.get(self.card(tab="journal")), "Присвоение статуса")

    def test_status_form_requires_comments_without_persisting_side_effects(self):
        self.client.force_login(self.dsk)
        for status in (ExecutionStatus.PARTIAL, ExecutionStatus.NOT_DONE):
            with self.subTest(status=status):
                event = make_event()
                make_report(event, self.period, state=ReportState.SUBMITTED)
                before = persisted_state(*REPORT_ROWS, root=self.root)
                with self.captureOnCommitCallbacks(execute=True) as callbacks:
                    response = self.client.post(self.route("status", event=event), {"status-status": status})
                self.assertIn("Для выбранного статуса укажите комментарий.",
                              response.context["status_form"].errors["comment"])
                self.assertEqual(callbacks, [])
                self.assertEqual(persisted_state(*REPORT_ROWS, root=self.root), before)

    def test_denied_editors_cannot_create_or_change_a_report_or_upload(self):
        unassigned_official = make_user(role=Role.OFFICIAL, department=self.department)
        unassigned_head = make_user(role=Role.DEPT_HEAD, department=self.outsider.department)
        make_observer(self.event, unassigned_head)
        for user in (self.other_staff, self.observer, self.leader, self.admin, self.outsider,
                     unassigned_official, unassigned_head):
            for action in ("draft", "submit"):
                for existing in (False, True):
                    with self.subTest(user=user.email, action=action, existing=existing):
                        period = make_period(year=2000 + ReportingPeriod.objects.count())
                        if existing:
                            make_report(self.event, period, actual_binary=False, executor_comment="Частный отчёт")
                        self.client.force_login(user)
                        before = persisted_state(*REPORT_ROWS, root=self.root)
                        expected = 404 if user == self.outsider else 403
                        with self.captureOnCommitCallbacks(execute=True) as callbacks:
                            response = self.client.post(self.route(action, pk=period.pk), {
                                "actual_binary": "yes", "attachments": [pdf()],
                            })
                        self.assertNotContains(response, "Частный отчёт", status_code=expected)
                        self.assertEqual(callbacks, [])
                        self.assertEqual(persisted_state(*REPORT_ROWS, root=self.root), before)

    def test_each_editor_can_save_and_submit_draft_and_returned_reports(self):
        unrelated_dsk = make_user(role=Role.DSK)
        forged_period = make_period(year=2024)
        self.client.force_login(self.responsible)
        form = self.client.get(self.card()).context["draft_form"]
        self.assertEqual(set(form.fields), {"actual_binary", "executor_comment", "attachments", "revision"})
        for user in (self.responsible, self.head, self.official, unrelated_dsk):
            for state in (ReportState.DRAFT, ReportState.RETURNED):
                with self.subTest(role=user.role, state=state):
                    event = make_event()
                    if user != unrelated_dsk:
                        make_assignee(event, self.official if user == self.official else self.department,
                                      responsible_user=self.responsible if user != self.official else None)
                    report = make_report(event, self.period, state=state, actual_binary=False)
                    self.client.force_login(user)
                    data = {
                        "actual_binary": "yes", "executor_comment": "Новый результат",
                        "actual_value": "100", "execution_status": ExecutionStatus.DONE,
                        "state": ReportState.ACCEPTED, "event": self.event.pk,
                        "reporting_period": forged_period.pk, "reporting_period_id": forged_period.pk,
                        "submitted_by": self.admin.pk, "submitted_at": "2024-01-01T00:00",
                    }
                    count = EventReport.objects.count()
                    self.assertEqual(self.client.post(self.route("draft", event=event), data).status_code, 302)
                    report.refresh_from_db()
                    self.assertEqual((report.actual_binary, report.executor_comment, report.state),
                                     (True, "Новый результат", state))
                    self.assertEqual((report.actual_value, report.execution_status,
                                      report.submitted_by_id, report.submitted_at), (None, None, None, None))
                    now = timezone.now()
                    self.assertEqual(self.client.post(self.route("submit", event=event), data).status_code, 302)
                    report.refresh_from_db()
                    self.assertEqual((report.event_id, report.reporting_period_id), (event.pk, self.period.pk))
                    self.assertEqual((report.state, report.submitted_by_id, report.submitted_at),
                                     (ReportState.SUBMITTED, user.pk, now))
                    self.assertIsNone(report.execution_status)
                    self.assertEqual(EventReport.objects.count(), count)

    def test_observer_sees_read_only_report(self):
        make_report(self.event, self.period, actual_binary=False)
        self.client.force_login(self.observer)
        response = self.client.get(self.card())
        self.assertContains(response, "<dd>Нет</dd>", html=True)
        self.assertNotContains(response, "Сохранить черновик")

    def test_review_routes_and_russian_invalid_transition_message(self):
        self.client.force_login(self.dsk)
        self.assertContains(self.client.post(self.route("return"), {"return-comment": "Уточните"}, follow=True), "Сначала заполните отчёт.")
        response = self.client.post(self.route("deadline"), {"deadline": self.period.submission_deadline.isoformat()})
        self.assertEqual(response.status_code, 302)
        report = EventReport.objects.get()
        self.assertEqual(report.deadline_override, self.period.submission_deadline)
        self.client.post(self.route("submit"), {"actual_binary": "yes"})
        self.assertContains(self.client.post(self.route("return"), {"return-comment": ""}), "Обязательное поле.")
        self.assertEqual(self.client.post(self.route("return"), {"return-comment": "Уточните"}).status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.RETURNED)
        self.client.post(self.route("submit"), {"actual_binary": "yes"})
        self.client.post(self.route("status"), {"status-status": ExecutionStatus.DONE})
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
        before = persisted_state(*REPORT_ROWS, root=self.root)
        response = self.client.post(self.route("submit"), {"actual_binary": "yes", "attachments": [pdf()]}, follow=True)
        self.assertEqual(persisted_state(*REPORT_ROWS, root=self.root), before)
        self.assertContains(response, "Приём отчётов за этот период ещё не начался.", status_code=403)
        self.assertFalse(Attachment.objects.exists())
        self.assertFalse(list(self.root.rglob("*.pdf")))

    @override_settings(DATA_UPLOAD_MAX_NUMBER_FILES=30)
    def test_upload_validation_and_throttle_count_files(self):
        self.client.force_login(self.responsible)
        for index, name in enumerate(("a.php", "a.html", "a.svg", "a.exe", "a.pdf")):
            upload = SimpleUploadedFile(name, b"text", content_type="text/plain")
            response = self.client.post(self.route("draft"), {"attachments": [upload]})
            self.assertContains(response, "не разрешены" if index < 4 else "Содержимое файла не соответствует")
        self.assertFalse(Attachment.objects.exists())
        before = persisted_state(*REPORT_ROWS, root=self.root)
        response = self.client.post(self.route("draft"), {"attachments": [pdf() for _ in range(26)]})
        self.assertContains(response, "Слишком много запросов", status_code=429)
        self.assertEqual(persisted_state(*REPORT_ROWS, root=self.root), before)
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
        disposition = Message()
        disposition["Content-Disposition"] = response["Content-Disposition"]
        self.assertEqual(disposition.get_content_disposition(), "attachment")
        self.assertEqual(disposition.get_filename(), "Отчёт.pdf")
        payload = b"%PDF-1.4\n%%EOF\n"
        self.assertEqual((newer.size, newer.sha256, newer.mime),
                         (len(payload), sha256(payload).hexdigest(), "application/pdf"))
        path = Path(newer.path)
        self.assertEqual(path.parent, Path("attachments") / str(newer.event_report_id))
        self.assertEqual(UUID(path.stem).version, 4)
        self.assertEqual((self.root / path).read_bytes(), payload)
        self.assertEqual(self.client.get(f"/storage/private/{path}").status_code, 404)
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.4\n%%EOF\n")
        self.assertContains(self.client.get(self.card(tab="documents")), "Версия 2")
        csrf_client = FormClient(enforce_csrf_checks=True)
        csrf_client.force_login(self.responsible)
        self.assertEqual(csrf_client.post(delete).status_code, 403)
        self.assertEqual(self.client.get(delete).status_code, 405)
        self.assertEqual(self.client.post(delete).status_code, 302)
        newer.refresh_from_db()
        self.assertEqual(newer.deleted_at, timezone.now())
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

    def test_locked_reports_forbid_draft_and_submit(self):
        closed = make_period(year=2025, closed_at=timezone.now())
        for user in (self.responsible, self.dsk):
            for state, period, message in (
                (ReportState.SUBMITTED, self.period, "Этот отчёт сейчас недоступен для редактирования."),
                (ReportState.ACCEPTED, self.period, "Этот отчёт сейчас недоступен для редактирования."),
                (ReportState.DRAFT, closed, "Отчётный период закрыт."),
            ):
                for action in ("draft", "submit"):
                    with self.subTest(role=user.role, state=state, action=action):
                        event = make_event()
                        make_assignee(event, self.department, responsible_user=self.responsible)
                        make_report(event, period, state=state, actual_binary=True)
                        self.client.force_login(user)
                        before = persisted_state(*REPORT_ROWS, root=self.root)
                        with self.captureOnCommitCallbacks(execute=True):
                            response = self.client.post(self.route(action, event=event, pk=period.pk), {
                                "actual_binary": "no", "attachments": [pdf()],
                            })
                        self.assertContains(response, message, status_code=403)
                        self.assertEqual(persisted_state(*REPORT_ROWS, root=self.root), before)

    def test_dsk_reopens_period_then_report_for_executor(self):
        self.period.closed_at = timezone.now()
        self.period.save(update_fields=["closed_at"])
        report = make_report(self.event, self.period, state=ReportState.ACCEPTED,
                             actual_binary=False, execution_status=ExecutionStatus.DONE)
        self.client.force_login(self.dsk)
        before = persisted_state(*REPORT_ROWS)
        self.assertContains(self.client.post(self.route("reopen")), "Сначала откройте отчётный период.")
        self.assertEqual(persisted_state(*REPORT_ROWS), before)
        self.assertEqual(self.client.post(reverse("adminpanel:reopen_period", args=[self.period.pk])).status_code, 302)
        self.period.refresh_from_db()
        self.assertIsNone(self.period.closed_at)
        self.assertEqual(self.client.post(self.route("reopen")).status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.DRAFT)
        self.client.force_login(self.responsible)
        self.assertEqual(self.client.post(self.route("draft"), {"actual_binary": "yes"}).status_code, 302)
        report.refresh_from_db()
        self.assertIs(report.actual_binary, True)
        self.assertEqual(self.client.post(self.route("submit"), {"actual_binary": "yes"}).status_code, 302)
        report.refresh_from_db()
        self.assertEqual((report.state, report.submitted_by, report.submitted_at),
                         (ReportState.SUBMITTED, self.responsible, timezone.now()))

    def test_event_card_query_count_stays_constant_as_assignments_and_evidence_grow(self):
        self.client.force_login(self.responsible)
        report = make_report(self.event, self.period)
        make_attachment(report)
        assignment_types()
        url = self.card(tab="documents")
        # The sliding session adds one UPDATE within an atomic savepoint.
        with self.assertNumQueries(20):
            self.assertContains(self.client.get(url), "Приказ.pdf")
        for year in range(2016, 2025):
            make_assignee(self.event, make_department(), is_lead=False)
            other = make_report(self.event, make_period(year=year))
            make_attachment(other, original_name=f"Приказ {year}.pdf")
            make_attachment(other, original_name=f"Протокол {year}.pdf")
        for number in range(29):
            make_attachment(report, original_name=f"Документ {number:02}.pdf")
        with self.assertNumQueries(20):
            response = self.client.get(url)
            self.assertContains(response, ">Удалить</a>", count=25)
            self.assertNotContains(response, "Протокол 2024.pdf")
        second = self.client.get(url + "&page=2")
        self.assertContains(second, "Приказ.pdf")
        self.assertContains(second, ">Удалить</a>", count=5)

    def test_submitted_card_loads_actor_in_the_report_query(self):
        submitter = make_user(first_name="Егор", last_name="Волков")
        make_report(self.event, self.period, state=ReportState.SUBMITTED,
                    submitted_at=timezone.now(), submitted_by=submitter)
        self.client.force_login(self.dsk)
        assignment_types()
        with self.assertNumQueries(17):
            response = self.client.get(self.card(period=self.period.pk))
            self.assertContains(response, submitter.get_full_name(), count=1)

    def test_review_forms_have_distinct_ids_and_keep_invalid_deadline_for_selected_period(self):
        old_period = make_period(year=self.period.year - 1)
        make_report(self.event, old_period, state=ReportState.SUBMITTED)
        self.client.force_login(self.dsk)
        response = self.client.get(self.card(tab="history", period=old_period.pk))
        self.assertContains(response, f'?tab=report&amp;period={old_period.pk}')
        response = self.client.get(self.card(period=old_period.pk))
        for field in ("id_status-comment", "id_return-comment"):
            self.assertContains(response, f'id="{field}"', count=1)
            self.assertContains(response, f'for="{field}"', count=1)
        invalid = (old_period.submission_opens_on - timedelta(days=1)).isoformat()
        response = self.client.post(self.route("deadline", pk=old_period.pk), {"deadline": invalid})
        self.assertContains(response, "Срок должен быть не раньше начала приёма.")
        self.assertContains(response, f'value="{invalid}"')
        self.assertEqual(response.context["period"], old_period)
        self.assertContains(response, f'href="{self.card()}?tab=history&amp;period={old_period.pk}"')
        self.assertIsNone(EventReport.objects.get().deadline_override)


    def test_submission_failure_rolls_back_draft_and_upload_and_keeps_bound_form(self):
        self.client.force_login(self.responsible)
        report = make_report(self.event, self.period, actual_binary=False, executor_comment="Сохранённый черновик")
        with patch("apps.reports.workflow.ReportWorkflow.submit",
                   side_effect=ValidationError("Проверьте данные перед отправкой.")):
            response = self.client.post(self.route("submit"), {
                "actual_binary": "yes", "executor_comment": "Введённый комментарий", "attachments": [pdf()],
            })
        self.assertContains(response, "Проверьте данные перед отправкой.")
        self.assertContains(response, "Введённый комментарий")
        self.assertTrue(response.context["draft_form"].is_bound)
        report.refresh_from_db()
        self.assertEqual((report.state, report.actual_binary, report.executor_comment),
                         (ReportState.DRAFT, False, "Сохранённый черновик"))
        self.assertFalse(Attachment.objects.exists())
        self.assertFalse(list(self.root.rglob("*.pdf")))

    def test_numeric_report_accepts_russian_decimal_and_grouped_amount(self):
        self.event.target_type = TargetType.AMOUNT
        self.event.target_value = Decimal("2000000")
        self.event.save()
        self.client.force_login(self.responsible)
        self.assertContains(self.client.get(self.card(period=self.period.pk)), 'inputmode="decimal"')
        for value, stored in (("12,5", "12.50"), ("1 250 000,50", "1250000.50"), ("1 350 000,50", "1350000.50")):
            with self.subTest(value=value):
                response = self.client.post(self.route("draft"), {"actual_value": value}, follow=True)
                self.assertContains(response, "Отчёт сохранён.")
                self.assertEqual(EventReport.objects.get().actual_value, Decimal(stored))

    def test_review_form_errors_preserve_prefixed_field_values_in_rendered_panel(self):
        report = make_report(self.event, self.period, state=ReportState.ACCEPTED, execution_status=ExecutionStatus.DONE)
        self.client.force_login(self.dsk)
        before = persisted_state(*REPORT_ROWS)
        response = self.client.post(self.route("status"), {
            "status-status": ExecutionStatus.PARTIAL, "status-comment": "Подготовили часть документов",
        })
        self.assertContains(response, "Укажите причину изменения статуса.")
        self.assertContains(response, "Подготовили часть документов")
        self.assertContains(response, 'name="status-comment"')
        self.assertContains(response, 'id="id_status-reason_error"')
        self.assertEqual(persisted_state(*REPORT_ROWS), before)
        response = self.client.post(self.route("status"), {
            "status-status": ExecutionStatus.DONE, "status-comment": "Комментарий остался",
        })
        self.assertContains(response, "Этот статус уже присвоен.")
        self.assertContains(response, "Комментарий остался")
        self.assertEqual(persisted_state(*REPORT_ROWS), before)
        response = self.client.post(self.route("return"), {"return-comment": "Уточните список документов"})
        self.assertContains(response, "Вернуть на доработку можно только отчёт на проверке.")
        self.assertContains(response, "Уточните список документов")
        self.assertContains(response, 'for="id_return-comment"')
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.ACCEPTED)
        self.assertEqual(report.status_comment, "")
        self.assertEqual(persisted_state(*REPORT_ROWS), before)

    def test_documents_group_each_filename_per_period_and_confirm_the_selected_version(self):
        other = make_period(year=self.period.year - 1)
        current, older = make_report(self.event, self.period), make_report(self.event, other)
        filename = "Приказ <экземпляр>.pdf"
        first = make_attachment(current, original_name=filename)
        second = make_attachment(current, original_name=filename, previous=first, version=2)
        another_period = make_attachment(older, original_name=filename)
        self.client.force_login(self.responsible)
        origin = reverse("plan:tasks")
        documents = self.card(tab="documents", period=self.period.pk, **{"from": origin})
        response = self.client.get(documents)
        self.assertContains(response, f"<h3 class=\"font-semibold wrap-anywhere\">{escape(filename)}</h3>", count=1)
        self.assertContains(response, "Предыдущие версии", count=1)
        html = response.content.decode()
        newer_link, first_link, older_link = (
            self.route("download", pk=attachment.pk) for attachment in (second, first, another_period)
        )
        self.assertLess(html.index(newer_link), html.index(first_link))
        self.assertNotContains(response, older_link)
        previous = self.client.get(self.card(tab="documents", period=other.pk))
        self.assertContains(previous, older_link)
        self.assertNotContains(previous, newer_link)
        query = {"period": self.period.pk}
        confirm = reverse("plan:reports:confirm_attachment_delete", args=[self.event.pk, second.pk],
                          query=query | {"from": origin})
        delete = reverse("plan:reports:delete_attachment", args=[self.event.pk, second.pk], query=query)
        self.assertContains(response, f'href="{escape(confirm)}"')
        csrf = FormClient(enforce_csrf_checks=True)
        csrf.force_login(self.responsible)
        response = csrf.get(confirm)
        self.assertContains(response, f"Удалить файл «{escape(filename)}», версия 2?")
        self.assertContains(response, f'method="post" action="{delete}"')
        self.assertContains(response, f'name="from" value="{origin}"', count=1)
        second.refresh_from_db()
        self.assertIsNone(second.deleted_at)
        self.assertEqual(csrf.post(delete).status_code, 403)
        data = {"csrfmiddlewaretoken": csrf.cookies["csrftoken"].value, "from": origin}
        invalid = csrf.post(delete, data | {"revision": "invalid"})
        self.assertContains(invalid, f'name="from" value="{origin}"', count=1)
        self.assertContains(invalid, f'href="{escape(documents)}"')
        response = csrf.post(delete, data, follow=True)
        self.assertRedirects(response, documents)
        self.assertContains(response, "Документ удалён.")
        self.assertNotContains(response, "Предыдущие версии")
        self.assertContains(response, self.route("download", pk=first.pk))
        remaining = self.route("confirm_attachment_delete", pk=first.pk)
        csrf.force_login(self.outsider)
        self.assertEqual(csrf.get(remaining).status_code, 404)
        csrf.force_login(self.observer)
        self.assertEqual(csrf.get(remaining).status_code, 403)

    def test_report_notifications_open_the_exact_non_current_period(self):
        earlier = make_period(year=self.period.year - 1)
        self.client.force_login(self.responsible)
        self.assertEqual(self.client.post(self.route("submit", pk=earlier.pk), {"actual_binary": "yes"}).status_code, 302)
        self.client.force_login(self.dsk)
        card = self.card(period=earlier.pk)
        response = self.client.get(reverse("contacts"))
        self.assertContains(response, f'<a href="{card}#review">Отчёт отправлен на проверку.')
        self.assertEqual(self.client.post(self.route("return", pk=earlier.pk), {"return-comment": "Дополните сведения."})
                         .status_code, 302)
        self.client.force_login(self.responsible)
        response = self.client.get(reverse("contacts"))
        self.assertContains(response, f'<a href="{card}">Отчёт возвращён на доработку.')

    def test_attachment_delete_respects_state_and_editor_role(self):
        closed = make_period(year=2024, closed_at=timezone.now())
        for state, period, user, allowed in (
            (ReportState.RETURNED, self.period, self.responsible, True),
            (ReportState.ACCEPTED, self.period, self.responsible, False),
            (ReportState.DRAFT, closed, self.responsible, False),
            (ReportState.DRAFT, self.period, self.observer, False),
        ):
            with self.subTest(state=state, period=period.pk, role=user.role, allowed=allowed):
                event = make_event()
                make_assignee(event, self.department, responsible_user=self.responsible)
                make_observer(event, self.observer)
                attachment = make_attachment(make_report(event, period, state=state))
                path = self.root / attachment.path
                path.parent.mkdir(parents=True)
                path.write_bytes(b"%PDF-1.4")
                self.client.force_login(user)
                before = persisted_state(*REPORT_ROWS, root=self.root)
                response = self.client.post(self.route("delete_attachment", event=event, pk=attachment.pk))
                self.assertEqual(response.status_code, 302 if allowed else 403)
                attachment.refresh_from_db()
                if allowed:
                    self.assertEqual(attachment.deleted_at, timezone.now())
                    self.assertEqual(path.read_bytes(), b"%PDF-1.4")
                else:
                    self.assertEqual(persisted_state(*REPORT_ROWS, root=self.root), before)

    def test_download_rejects_missing_and_out_of_report_paths(self):
        report = make_report(self.event, self.period)
        sibling = self.root / "attachments" / "foreign.pdf"
        sibling.parent.mkdir()
        sibling.write_bytes(b"%PDF-foreign-private-marker")
        self.client.force_login(self.responsible)
        for version, path in enumerate((None, sibling.relative_to(self.root), Path("../foreign.pdf")), 1):
            with self.subTest(path=path):
                attachment = make_attachment(report, version=version, **({"path": str(path)} if path else {}))
                response = self.client.get(self.route("download", pk=attachment.pk))
                self.assertFalse(response.streaming)
                self.assertNotContains(response, "foreign-private-marker", status_code=404)

    def test_declared_upload_size_mismatch_rolls_back_prior_files_and_draft(self):
        from dataclasses import replace

        from apps.reports.files import AttachmentStorage

        original = AttachmentStorage.validate
        self.client.force_login(self.responsible)
        for offset in (-1, 1):
            with self.subTest(offset=offset):
                before = persisted_state(*REPORT_ROWS, root=self.root)

                def mismatched_size(upload, *, offset=offset, **kwargs):
                    valid = original(upload, **kwargs)
                    return replace(valid, size=valid.size + offset) if upload.name == "Другой.pdf" else valid

                with patch.object(AttachmentStorage, "validate", side_effect=mismatched_size):
                    response = self.client.post(self.route("draft"), {
                        "actual_binary": "yes", "attachments": [pdf(), pdf("Другой.pdf")],
                    })
                self.assertContains(response, "Размер файла изменился при загрузке.")
                self.assertEqual(persisted_state(*REPORT_ROWS, root=self.root), before)

    def test_return_upload_and_soft_delete_record_exact_audit_context(self):
        from django.core.serializers.json import DjangoJSONEncoder

        from apps.core.enums import AuditAction
        from apps.core.tests.state import AUDIT_REQUEST, assert_audit

        report = make_report(self.event, self.period, state=ReportState.SUBMITTED)
        self.client.force_login(self.dsk)
        response = self.client.post(self.route("return"), {"return-comment": "Нужен приказ"}, **AUDIT_REQUEST)
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual((report.state, report.returned_at, report.return_comment),
                         (ReportState.RETURNED, timezone.now(), "Нужен приказ"))
        assert_audit(self, self.dsk, report, AuditAction.REPORT_RETURNED, {
            "event_id": self.event.pk,
            "state": {"before": ReportState.SUBMITTED, "after": ReportState.RETURNED},
            "return_comment": {"before": "", "after": "Нужен приказ"},
            "returned_at": {"before": None, "after": DjangoJSONEncoder().default(timezone.now())},
        }, timezone.now())
        self.client.force_login(self.responsible)
        upload = pdf("folder\\Приказ.pdf")
        self.assertEqual(self.client.post(self.route("draft"), {"attachments": [upload]}, **AUDIT_REQUEST).status_code, 302)
        evidence = report.attachments.get()
        changes = {"event_id": self.event.pk, "name": "Приказ.pdf", "version": 1}
        assert_audit(self, self.responsible, evidence, AuditAction.FILE_UPLOADED, changes, timezone.now())
        download = self.client.get(self.route("download", pk=evidence.pk))
        disposition = Message()
        disposition["Content-Disposition"] = download["Content-Disposition"]
        self.assertEqual(disposition.get_filename(), "Приказ.pdf")
        self.assertEqual(b"".join(download.streaming_content), b"%PDF-1.4\n%%EOF\n")
        deleted = self.client.post(self.route("delete_attachment", pk=evidence.pk), **AUDIT_REQUEST)
        self.assertEqual(deleted.status_code, 302)
        evidence.refresh_from_db()
        self.assertEqual(evidence.deleted_at, timezone.now())
        assert_audit(self, self.responsible, evidence, AuditAction.FILE_DELETED, changes, timezone.now())
        before = persisted_state(*REPORT_ROWS, root=self.root)
        self.assertEqual(self.client.post(self.route("delete_attachment", pk=evidence.pk)).status_code, 404)
        self.assertEqual(persisted_state(*REPORT_ROWS, root=self.root), before)
