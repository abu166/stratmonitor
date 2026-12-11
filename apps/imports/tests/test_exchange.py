from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from apps.core.enums import ExecutionStatus, Half, ImportAction, ImportStatus, JobStatus, ReportState, Role, TargetType
from apps.core.tests.form_client import FormClient
from apps.core.tests.factories import make_direction, make_event, make_period, make_report, make_user
from apps.exports.models import Export
from apps.imports.models import ImportBatch
from apps.plan.models import Event
from apps.reports.exchange import COLUMNS
from apps.reports.files import MIME
from apps.reports.models import EventReport, ReportStatusHistory


class WorkbookExchangeTests(TestCase):
    client_class = FormClient
    @classmethod
    def setUpTestData(cls):
        cls.dsk = make_user(role=Role.DSK)
        first = make_period(submission_deadline=date(2026, 10, 10))
        second = make_period(half=Half.SECOND)
        event = make_event(created_by=cls.dsk, code="+1.2.3", target_type=TargetType.PERCENT, target_value=45, unit="%")
        other = make_event(direction=make_direction(), created_by=cls.dsk, code=event.code)
        cls.draft = make_report(event, first, actual_value=20, executor_comment="  =значение\n")
        cls.accepted = make_report(event, second, actual_value=30, state=ReportState.ACCEPTED,
                                   execution_status=ExecutionStatus.PARTIAL, status_comment="@Подтверждено")
        make_report(other, first, actual_binary=False)

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(self.settings(STORAGE_PRIVATE_ROOT=root))
        self.client.force_login(self.dsk)

    def export(self, **filters):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("exports"), {
                "format": "xlsx", "start": "2026-01-01", "end": "2026-12-31", **filters,
            })
        self.assertEqual(response.status_code, 302)
        export = Export.objects.get()
        self.assertEqual(export.status, JobStatus.DONE, export.error)
        response = self.client.get(reverse("export_download", args=[export.pk]))
        return b"".join(response.streaming_content)

    def preview(self, data):
        response = self.client.post(reverse("imports"), {
            "file": SimpleUploadedFile("Отчёт.xlsx", data, content_type=MIME["xlsx"]),
        })
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].errors)
        batch = ImportBatch.objects.get()
        self.assertEqual(batch.status, ImportStatus.MAPPED)
        self.assertContains(self.client.get(response.url), "Лист «Обмен» распознан.")
        response = self.client.post(reverse("import_generate_preview", args=[batch.pk]), {
            "mapping_key": batch.summary["mapping_key"],
        })
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportStatus.PREVIEWED, batch.summary)
        return batch, response.url

    def apply(self, batch, url, *, statuses=False):
        response = self.client.post(url, {"preview_key": batch.summary["preview_key"], "apply_statuses": statuses})
        self.assertRedirects(response, url)
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportStatus.COMMITTED)

    def test_only_edited_actual_changes_across_plans_and_periods(self):
        workbook = load_workbook(BytesIO(self.export()))
        sheet = workbook["Обмен"]
        self.assertEqual([cell.value for cell in sheet[1]], list(map(str, COLUMNS.values())))
        sheet["G2"] = 25
        target = BytesIO()
        workbook.save(target)
        before_events = list(Event.objects.order_by("pk").values())
        before_reports = {row["id"]: row for row in EventReport.objects.values()}
        batch, url = self.preview(target.getvalue())
        self.assertEqual(list(batch.rows.values_list("action", flat=True)),
                         [ImportAction.UPDATE, ImportAction.SKIP, ImportAction.SKIP])
        self.apply(batch, url, statuses=True)
        self.assertEqual(batch.summary["applied_rows"], 1)
        self.assertEqual(list(Event.objects.order_by("pk").values()), before_events)
        reports = {row["id"]: row for row in EventReport.objects.values()}
        changed = reports.pop(self.draft.pk)
        original = before_reports.pop(self.draft.pk)
        self.assertEqual(reports, before_reports)
        self.assertEqual(changed, original | {
            "actual_value": Decimal("25"), "revision": changed["revision"], "updated_at": changed["updated_at"],
        })
        self.assertEqual(ReportStatusHistory.objects.count(), 0)

    def test_unchanged_workbook_completes_with_zero_changes(self):
        data = self.export()
        before = list(EventReport.objects.order_by("pk").values())
        batch, url = self.preview(data)
        self.assertEqual(batch.summary["skip"], 3)
        self.assertFalse(any(row.errors for row in batch.rows.all()))
        self.apply(batch, url, statuses=True)
        self.assertEqual(batch.summary["applied_rows"], 0)
        self.assertEqual(list(EventReport.objects.order_by("pk").values()), before)
        self.assertEqual(ReportStatusHistory.objects.count(), 0)

    def test_report_deadline_changes_separately_and_accepted_fact_requires_reopen(self):
        workbook = load_workbook(BytesIO(self.export()))
        sheet = workbook["Обмен"]
        sheet["J2"] = "12.10.2026"
        sheet["G3"] = 95
        output = BytesIO()
        workbook.save(output)
        batch, url = self.preview(output.getvalue())
        self.assertEqual(batch.rows.get(row_number=3).errors, ["Этот отчёт сейчас недоступен для редактирования."])
        deadline = self.draft.event.deadline
        self.apply(batch, url)
        self.draft.refresh_from_db()
        self.accepted.refresh_from_db()
        self.assertEqual(self.draft.deadline_override, date(2026, 10, 12))
        self.assertEqual(self.draft.event.deadline, deadline)
        self.assertEqual(self.accepted.actual_value, 30)

    def test_empty_exchange_completes_with_zero_changes(self):
        batch, url = self.preview(self.export(year=2025))
        self.apply(batch, url)
        self.assertEqual(batch.summary["applied_rows"], 0)

    def test_status_change_uses_review_and_preserves_an_unchanged_fact(self):
        workbook = load_workbook(BytesIO(self.export()))
        workbook["Обмен"]["M3"] = "НЕ ИСПОЛНЕНО"
        workbook["Обмен"]["L3"] = "Не подтверждён результат"
        output = BytesIO()
        workbook.save(output)
        batch, url = self.preview(output.getvalue())
        self.apply(batch, url, statuses=True)
        self.accepted.refresh_from_db()
        self.assertEqual(self.accepted.actual_value, 30)
        self.assertEqual(self.accepted.state, ReportState.ACCEPTED)
        self.assertEqual(self.accepted.execution_status, ExecutionStatus.NOT_DONE)
        self.assertEqual(self.accepted.status_comment, "Не подтверждён результат")
        change = ReportStatusHistory.objects.get(event_report=self.accepted)
        self.assertEqual((change.from_status, change.to_status, change.reason),
                         (ExecutionStatus.PARTIAL, ExecutionStatus.NOT_DONE, "Импорт"))
