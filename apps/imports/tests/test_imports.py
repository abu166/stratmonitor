from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from docx import Document
from openpyxl import Workbook

from apps.audit.models import AuditLog
from apps.core.enums import ExecutionStatus, ImportAction, ImportStatus, ReportState, Role
from apps.core.tests.factories import (
    make_assignee, make_department, make_direction, make_event, make_import_batch, make_period, make_user,
)
from apps.imports.mapping import ImportMapper
from apps.imports.models import ImportBatch
from apps.imports.preview import ImportPreview
from apps.imports.readers import read_table
from apps.plan.models import Event
from apps.reports.models import EventReport
from apps.reports.files import MIME

HEADERS = ["Код", "Название", "Направление", "Исполнители", "Цель", "Единица измерения",
           "Срок", "Факт", "Статус", "Комментарий"]


def fixture(kind, rows):
    output = BytesIO()
    if kind == "xlsx":
        book = Workbook()
        book.active.title = "Титул"
        book.active.append(["План"])
        selected = book.create_sheet("Отчёт")
        selected.append(["Заголовок отчёта", "2026"])
        for values in [HEADERS, *rows]:
            selected.append(values)
        book.save(output)
    else:
        document = Document()
        document.add_table(rows=1, cols=1).cell(0, 0).text = "Титул"
        table = document.add_table(rows=0, cols=len(HEADERS))
        for values in [HEADERS, *rows]:
            for cell, value in zip(table.add_row().cells, values):
                cell.text = str(value) if value is not None else ""
        document.save(output)
    return SimpleUploadedFile(f"План.{kind}", output.getvalue(), content_type=MIME[kind])


class ImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dsk = make_user(role=Role.DSK)
        cls.direction = make_direction()
        cls.period = make_period()
        cls.dept = make_department(short_name="Наука")
        cls.official = make_user(role=Role.OFFICIAL, first_name="Елена", last_name="Иванова")
        cls.row = ["1.9.9", "Проверить результаты", 1, " Наука; Иванова Елена ",
                   "10,00", "чел.", "30.09.2026", "7,50", " Частично исполнено ", "Есть подтверждение"]

    def setUp(self):
        cache.clear()
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=Path(temporary.name)))
        self.client.force_login(self.dsk)

    def upload(self, kind="xlsx", rows=None):
        response = self.client.post(reverse("imports"), {"file": fixture(kind, rows or [self.row])})
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].errors)
        batch = ImportBatch.objects.latest("pk")
        url = reverse("import_mapping", args=[batch.pk])
        self.assertEqual(response.url, url)
        step = self.client.get(url)
        self.assertContains(step, "Выбрать таблицу")
        return batch, f"{url}?table=1"

    def preview(self, batch, url):
        mapping = self.client.get(url)
        self.assertContains(mapping, "Предпросмотр")
        initial = mapping.context["form"].initial
        response = self.client.post(url, initial | {"plan": self.direction.strategic_plan_id, "period": self.period.pk})
        target = reverse("import_preview", args=[batch.pk])
        self.assertRedirects(response, target)
        batch.refresh_from_db()
        return target

    def test_xlsx_full_flow_applies_status_and_audits_workflow(self):
        batch, url = self.upload()
        preview = self.preview(batch, url)
        row = batch.rows.get()
        self.assertEqual((row.row_number, row.action), (3, ImportAction.CREATE))
        self.assertEqual((row.parsed["target"], row.parsed["actual"], row.parsed["status"]),
                         ("10.00", "7.50", ExecutionStatus.PARTIAL))
        self.assertTrue(self.client.post(preview, {
            "preview_key": batch.summary["preview_key"], "apply_statuses": True,
        }).url.endswith("/preview/"))
        report = EventReport.objects.get()
        self.assertEqual((report.execution_status, report.state, report.status_comment),
                         (ExecutionStatus.PARTIAL, ReportState.ACCEPTED, "Импорт"))
        self.assertIsNone(report.submitted_at)
        self.assertEqual(report.status_history.get().comment, "Импорт")
        self.assertEqual(report.event.assignees.count(), 2)
        self.assertEqual(report.event.assignees.get(is_lead=True).assignable, self.dept)
        self.assertTrue(AuditLog.objects.filter(action="import", user=self.dsk, subject_id=batch.pk).exists())
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportStatus.COMMITTED)

    def test_docx_flow_updates_without_assigning_status_preserves_comment_and_responsible(self):
        event = make_event(direction=self.direction, code=self.row[0], title="До импорта")
        worker = make_user(department=self.dept)
        make_assignee(event, self.dept, responsible_user=worker)
        batch, url = self.upload("docx")
        preview = self.preview(batch, url)
        self.assertEqual(batch.rows.get().action, ImportAction.UPDATE)
        self.assertEqual(self.client.post(preview, {"preview_key": batch.summary["preview_key"]}).status_code, 302)
        report = EventReport.objects.get(event=event)
        self.assertIsNone(report.execution_status)
        self.assertEqual(report.state, ReportState.DRAFT)
        self.assertIn("Статус из файла: Частично исполнено", report.executor_comment)
        self.assertIn("Есть подтверждение", report.executor_comment)
        self.assertFalse(report.status_history.exists())
        event.refresh_from_db()
        self.assertEqual(event.title, self.row[1])
        self.assertEqual(event.assignees.get(is_lead=True).responsible_user_id, worker.pk)

    def test_mapping_and_preview_validation(self):
        mapper = ImportMapper(HEADERS)
        mapper.remember(self.dsk, {"code": 0, "title": 4})
        self.assertEqual(ImportMapper([" КОД ", *HEADERS[1:]]).initial(self.dsk), {"code": 0, "title": 4})
        preview = ImportPreview(self.dsk, self.direction.strategic_plan)
        for status, converted in (("ИСПОЛНЕНО", "done"), ("частично исполнено", "partial"), ("в работе", "in_progress"),
                                  ("не исполнено", "not_done"), ("+", "done"), ("-", "not_done")):
            row, = preview.rows([(2, {"code": "1", "title": "Название", "direction": "1", "executors": "Наука",
                                      "deadline": "30.09.2026", "status": status, "actual": "+"})])
            self.assertEqual(row.parsed["status"], converted)
            self.assertIs(row.parsed["actual"], True)
        bad = {"code": "X", "title": "Тест", "direction": "5", "executors": "Неизвестный",
               "deadline": "99.09.2026", "target": "NaN", "actual": "abc"}
        rows = preview.rows([(3, bad), (4, bad)])
        self.assertTrue(all(row.action == ImportAction.SKIP for row in rows))
        self.assertGreaterEqual(len(rows[0].errors), 5)
        self.assertIn("Код повторяется в исходном файле.", rows[0].errors)

    def test_file_checks_limits_owner_and_role(self):
        for user in (make_user(role=Role.ADMIN, is_superuser=True), make_user(role=Role.LEADERSHIP), make_user()):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("imports")).status_code, 403)
            self.assertEqual(self.client.post(reverse("imports"), {"file": fixture("docx", [self.row])}).status_code, 403)
        self.client.force_login(self.dsk)
        foreign = make_import_batch()
        for route in ("import_mapping", "import_preview"):
            self.assertEqual(self.client.get(reverse(route, args=[foreign.pk])).status_code, 404)
            self.assertEqual(self.client.post(reverse(route, args=[foreign.pk])).status_code, 404)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.dsk)
        self.assertEqual(csrf.post(reverse("imports"), {"file": fixture("xlsx", [self.row])}).status_code, 403)
        bad = SimpleUploadedFile("bad.xlsx", b"%PDF-1.4", content_type=MIME["xlsx"])
        self.assertContains(self.client.post(reverse("imports"), {"file": bad}), "не соответствует формату")
        with override_settings(STRATMONITOR=settings.STRATMONITOR | {"import_max_mb": 0}):
            self.assertContains(self.client.post(reverse("imports"), {"file": fixture("xlsx", [self.row])}),
                                "размером до")
        with override_settings(STRATMONITOR=settings.STRATMONITOR | {"import_max_rows": 2}):
            with self.assertRaises(ValidationError):
                read_table([HEADERS, self.row, self.row, self.row])

    def test_stale_preview_and_rate_limit_have_no_side_effects(self):
        batch, url = self.upload()
        preview = self.preview(batch, url)
        self.assertContains(self.client.post(preview, {"preview_key": "2fbcd869-8013-43ff-a306-a70dea667806"}),
                            "Предпросмотр изменился.")
        self.assertFalse(Event.objects.exists())
        for _ in range(2):
            self.client.post(reverse("imports"), {})
        self.assertContains(self.client.post(reverse("imports"), {}), "Слишком много запросов", status_code=429)
