from datetime import timedelta
from decimal import Decimal
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.enums import ExecutionStatus, ReportState, Role, TargetType
from apps.core.tests.factories import (
    make_assignee, make_attachment, make_current_period, make_department, make_event, make_observer, make_period, make_report, make_user,
)
from apps.plan.visibility import assignment_types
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
                self.assertEqual(self.client.post(self.route("status"), {"status-status": ExecutionStatus.DONE}).status_code, 403)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(self.route("status"), {"status-status": ExecutionStatus.DONE}).status_code, 404)
        self.client.force_login(self.dsk)
        response = self.client.get(self.card())
        self.assertContains(response, "ЧАСТИЧНО ИСПОЛНЕНО")
        response = self.client.post(self.route("status"), {"status-status": ExecutionStatus.PARTIAL})
        self.assertContains(response, "Для выбранного статуса укажите комментарий.")
        self.assertEqual(self.client.post(self.route("status"), {"status-status": ExecutionStatus.DONE}).status_code, 302)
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
        response = self.client.post(self.route("submit"), {"actual_binary": "yes", "attachments": [pdf()]}, follow=True)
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


    def test_event_card_query_count_stays_constant_as_assignments_and_evidence_grow(self):
        self.client.force_login(self.responsible)
        report = make_report(self.event, self.period)
        make_attachment(report)
        assignment_types()
        url = self.card(tab="documents")
        # The sliding session adds one UPDATE within an atomic savepoint.
        with self.assertNumQueries(19):
            self.assertContains(self.client.get(url), "Приказ.pdf")
        for year in range(2016, 2025):
            make_assignee(self.event, make_department(), is_lead=False)
            other = make_report(self.event, make_period(year=year))
            make_attachment(other, original_name=f"Приказ {year}.pdf")
            make_attachment(other, original_name=f"Протокол {year}.pdf")
        with self.assertNumQueries(19):
            response = self.client.get(url)
            self.assertContains(response, "Протокол 2024.pdf")
            self.assertContains(response, ">Удалить</a>", count=19)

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
        for value, stored in (("12,5", "12.50"), ("1 250 000,50", "1250000.50"), ("1 250 000,50", "1250000.50")):
            with self.subTest(value=value):
                response = self.client.post(self.route("draft"), {"actual_value": value}, follow=True)
                self.assertContains(response, "Отчёт сохранён.")
                self.assertEqual(EventReport.objects.get().actual_value, Decimal(stored))

    def test_review_form_errors_preserve_prefixed_field_values_in_rendered_panel(self):
        report = make_report(self.event, self.period, state=ReportState.ACCEPTED, execution_status=ExecutionStatus.DONE)
        self.client.force_login(self.dsk)
        response = self.client.post(self.route("status"), {
            "status-status": ExecutionStatus.PARTIAL, "status-comment": "Подготовили часть документов",
        })
        self.assertContains(response, "Укажите причину изменения статуса.")
        self.assertContains(response, "Подготовили часть документов")
        self.assertContains(response, 'name="status-comment"')
        self.assertContains(response, 'id="id_status-reason_error"')
        response = self.client.post(self.route("status"), {
            "status-status": ExecutionStatus.DONE, "status-comment": "Комментарий остался",
        })
        self.assertContains(response, "Этот статус уже присвоен.")
        self.assertContains(response, "Комментарий остался")
        response = self.client.post(self.route("return"), {"return-comment": "Уточните список документов"})
        self.assertContains(response, "Вернуть на доработку можно только отчёт на проверке.")
        self.assertContains(response, "Уточните список документов")
        self.assertContains(response, 'for="id_return-comment"')
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.ACCEPTED)
        self.assertEqual(report.status_comment, "")

    def test_documents_group_each_filename_per_period_and_confirm_the_selected_version(self):
        other = make_period(year=self.period.year - 1)
        current, older = make_report(self.event, self.period), make_report(self.event, other)
        filename = "Приказ <экземпляр>.pdf"
        first = make_attachment(current, original_name=filename)
        second = make_attachment(current, original_name=filename, previous=first, version=2)
        another_period = make_attachment(older, original_name=filename)
        self.client.force_login(self.responsible)
        documents = self.card(tab="documents", period=self.period.pk)
        response = self.client.get(documents)
        self.assertContains(response, f"<h3 class=\"font-semibold wrap-anywhere\">{escape(filename)}</h3>", count=2)
        self.assertContains(response, "Предыдущие версии", count=1)
        html = response.content.decode()
        links = [self.route("download", pk=attachment.pk) for attachment in (second, first, another_period)]
        self.assertEqual([html.index(link) for link in links], sorted(html.index(link) for link in links))
        query = {"period": self.period.pk}
        confirm = reverse("plan:reports:confirm_attachment_delete", args=[self.event.pk, second.pk], query=query)
        delete = reverse("plan:reports:delete_attachment", args=[self.event.pk, second.pk], query=query)
        self.assertContains(response, f'href="{confirm}"')
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.responsible)
        response = csrf.get(confirm)
        self.assertContains(response, f"Удалить файл «{escape(filename)}», версия 2?")
        self.assertContains(response, f'method="post" action="{delete}"')
        second.refresh_from_db()
        self.assertIsNone(second.deleted_at)
        self.assertEqual(csrf.post(delete).status_code, 403)
        response = csrf.post(delete, {"csrfmiddlewaretoken": csrf.cookies["csrftoken"].value}, follow=True)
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
