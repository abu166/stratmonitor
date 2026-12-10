from decimal import Decimal
from io import BytesIO
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from docx import Document
from openpyxl import Workbook, load_workbook

from apps.audit.models import AuditLog
from apps.core.enums import ExecutionStatus, Half, JobStatus, Role, TargetType
from apps.core.jobs import Job
from apps.core.tests.factories import (
    make_assignee, make_attachment, make_department, make_event, make_period, make_report, make_user,
)
from apps.exports.archive import zip_component
from apps.exports.excel import SafeCell
from apps.exports.models import Export


class SafeFormatTests(SimpleTestCase):
    def test_all_formula_prefixes_and_excel_error_values_are_strings(self):
        sheet = Workbook().active
        for number, prefix in enumerate(("=", "+", "-", "@", "\t", "\r"), 1):
            cell = sheet.cell(number, 1)
            SafeCell.set(cell, prefix + "текст")
            self.assertEqual((cell.value, cell.data_type), ("'" + prefix + "текст", "s"))
        SafeCell.set(sheet["B1"], "#REF!")
        self.assertEqual(sheet["B1"].data_type, "s")

    def test_numbers_with_more_than_15_significant_digits_export_exactly_as_text(self):
        book = Workbook()
        buffer = BytesIO()
        for coordinate, value in (("A1", Decimal("1234567890123456.78")), ("B1", 9876543210123456)):
            SafeCell.set(book.active[coordinate], value)
        book.save(buffer)
        sheet = load_workbook(buffer).active
        self.assertEqual((sheet["A1"].value, sheet["A1"].data_type), ("1234567890123456.78", "s"))
        self.assertEqual((sheet["B1"].value, sheet["B1"].data_type), ("9876543210123456", "s"))

    def test_zip_components_cannot_add_paths_and_respect_utf8_limit(self):
        for raw in ("..", "/secret", "a\\b/c", "C:\\private", "／../Файл.pdf", " . ", "т" * 180):
            clean = zip_component(raw)
            self.assertNotIn(clean, {"", ".", ".."})
            self.assertNotIn("/", clean)
            self.assertNotIn("\\", clean)
            self.assertLessEqual(len(clean.encode()), 100)


class ExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dsk = make_user(role=Role.DSK)
        cls.leader = make_user(role=Role.LEADERSHIP)
        cls.staff = make_user()
        cls.period1 = make_period()
        cls.period2 = make_period(half=Half.SECOND)
        cls.event = make_event(title="=1+2", code="+1.1", target_type=TargetType.AMOUNT,
                               target_value=Decimal("2500000.00"), unit="тг")
        cls.department = make_department()
        make_assignee(cls.event, cls.department)
        cls.report = make_report(cls.event, cls.period1, execution_status=ExecutionStatus.DONE,
                                 actual_value=Decimal("1812500.00"), status_comment="@Комментарий ДСК")
        make_report(cls.event, cls.period2, execution_status=ExecutionStatus.PARTIAL)
        outside = make_period(year=2025)
        make_report(cls.event, outside)
        removed = make_event(direction=cls.event.direction, deleted_at=timezone.now(), title="Удалённое мероприятие")
        make_report(removed, cls.period1, execution_status=ExecutionStatus.DONE)

    def setUp(self):
        cache.clear()
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=self.root))
        self.upload = make_attachment(self.report, original_name="Приказ.pdf")
        path = self.root / self.upload.path
        path.parent.mkdir(parents=True)
        path.write_bytes(b"%PDF-1.4")
        make_attachment(self.report, original_name="Удалён.pdf", deleted_at=timezone.now())

    def request_export(self, form="xlsx", user=None, **filters):
        user = user or self.dsk
        self.client.force_login(user)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("exports"), {
                "format": form, "start": "2026-09-30", "end": "2026-10-01", **filters,
            })
        self.assertRedirects(response, reverse("exports"))
        return Export.objects.filter(user=user).latest("pk")

    def download(self, export):
        response = self.client.get(reverse("export_download", args=[export.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn("attachment", response["Content-Disposition"])
        return BytesIO(b"".join(response.streaming_content))

    def test_excel_includes_overlapping_periods_and_escapes_text(self):
        export = self.request_export(department=self.department.pk, direction=self.event.direction_id)
        self.assertEqual(export.status, JobStatus.DONE, export.error)
        self.assertEqual(Job.objects.get().status, JobStatus.DONE)
        self.assertTrue(AuditLog.objects.filter(action="export", user=self.dsk, subject_id=str(export.pk)).exists())
        book = load_workbook(self.download(export))
        self.assertEqual(book.sheetnames, ["Сводка", "Мероприятия", "Департаменты", "Доказательства"])
        sheet = book["Мероприятия"]
        self.assertEqual(sheet.max_row, 3)
        for key, value in (("A2", "'+1.1"), ("C2", "'=1+2"), ("L2", "'@Комментарий ДСК")):
            self.assertEqual((sheet[key].value, sheet[key].data_type), (value, "s"))
        for key, value in (("E2", 2500000), ("F2", 1812500), ("G2", 72.5)):
            self.assertEqual((sheet[key].value, sheet[key].data_type), (value, "n"))
        self.assertEqual(sheet.freeze_panes, "A2")
        self.assertEqual(book["Доказательства"].max_row, 2)
        filtered = self.request_export(status=ExecutionStatus.PARTIAL)
        self.assertEqual(load_workbook(self.download(filtered))["Мероприятия"].max_row, 2)

    def test_word_and_zip_contain_selected_evidence(self):
        word = self.request_export("docx", self.leader)
        self.assertEqual(word.status, JobStatus.DONE, word.error)
        document = Document(self.download(word))
        self.assertAlmostEqual(document.sections[0].page_width.mm, 210, places=1)
        self.assertTrue(any(self.event.strategic_plan.title in paragraph.text for paragraph in document.paragraphs))
        self.assertTrue(any("Приказ.pdf" in paragraph.text for paragraph in document.paragraphs))
        self.assertTrue(any("ИСПОЛНЕНО" == cell.text for table in document.tables
                            for row in table.rows for cell in row.cells))
        result = self.request_export("zip")
        self.assertEqual(result.status, JobStatus.DONE, result.error)
        with ZipFile(self.download(result)) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            self.assertIn("report.xlsx", archive.namelist())
            path = next(name for name in archive.namelist() if name != "report.xlsx")
            self.assertEqual(len(PurePosixPath(path).parts), 3)
            self.assertTrue(path.endswith("/1_Приказ.pdf"))
            self.assertEqual(archive.read(path), b"%PDF-1.4")

    def test_roles_owner_method_csrf_and_rate_limit(self):
        export = self.request_export()
        url = reverse("export_download", args=[export.pk])
        for user in (self.staff, make_user(role=Role.ADMIN, is_superuser=True)):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("exports")).status_code, 403)
            self.assertEqual(self.client.post(reverse("exports")).status_code, 403)
            self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.leader)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.client.get(reverse("exports")), url)
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.leader)
        self.assertEqual(secure.post(reverse("exports"), {}).status_code, 403)
        self.client.force_login(self.dsk)
        self.assertEqual(self.client.post(url).status_code, 405)
        for _ in range(4):
            self.assertEqual(self.client.post(reverse("exports"), {}).status_code, 200)
        self.assertContains(self.client.post(reverse("exports"), {}), "Слишком много запросов", status_code=429)

    def test_zip_overflow_is_a_visible_failure_and_job_rechecks_access(self):
        with override_settings(STRATMONITOR=settings.STRATMONITOR | {"zip_max_bytes": 100}):
            export = self.request_export("zip")
        self.assertEqual(export.status, JobStatus.FAILED)
        self.assertIn("допустимый размер ZIP", export.error)
        self.assertEqual(export.path, "")
        self.assertFalse(list(self.root.glob("exports/*/*.zip")))
        with override_settings(JOBS_EAGER=False):
            queued = self.request_export()
            self.assertEqual(queued.status, JobStatus.QUEUED)
            self.dsk.role = Role.ADMIN
            self.dsk.save(update_fields=["role"])
            call_command("run_worker", once=True)
        queued.refresh_from_db()
        self.assertEqual(queued.status, JobStatus.FAILED)
        self.assertEqual(queued.path, "")

    def test_download_checks_current_visibility_of_exported_records(self):
        export = self.request_export()
        url = reverse("export_download", args=[export.pk])
        self.upload.deleted_at = timezone.now()
        self.upload.save(update_fields=["deleted_at"])
        self.assertEqual(self.client.get(url).status_code, 404)
        export = self.request_export()
        self.event.deleted_at = timezone.now()
        self.event.save(update_fields=["deleted_at"])
        self.assertEqual(self.client.get(reverse("export_download", args=[export.pk])).status_code, 404)

    def test_export_with_unknown_source_scope_requires_regeneration(self):
        export = self.request_export()
        self.assertTrue((self.root / export.path).is_file())
        export.source_scope = {}
        export.save(update_fields=["source_scope"])
        self.assertEqual(self.client.get(reverse("export_download", args=[export.pk])).status_code, 404)
        self.assertContains(self.client.get(reverse("exports")), "Сформируйте выгрузку заново.")

    def test_generated_export_with_empty_source_scope_is_downloadable(self):
        export = self.request_export(direction=make_event().direction_id)
        self.assertEqual(export.source_scope, {"events": [], "attachments": []})
        self.download(export)

    def test_historical_submission_deadline_survives_extension_in_card_excel_and_word(self):
        from datetime import UTC, date, datetime

        from apps.analytics.metrics import Timeliness
        from apps.reports.workflow import ReportWorkflow

        workflow = ReportWorkflow(self.dsk, now=lambda: datetime(2026, 10, 2, 6, tzinfo=UTC), mail=False)
        report = workflow.submit(self.report)
        self.assertEqual(report.submitted_deadline, date(2026, 9, 30))
        workflow.change_deadline(report, date(2026, 10, 5))
        report.refresh_from_db()
        self.assertEqual(Timeliness.delay(report), 2)
        self.client.force_login(self.dsk)
        self.assertContains(self.client.get(reverse("plan:detail", args=[self.event.pk],
                                                   query={"period": self.period1.pk})), "С опозданием")
        export = self.request_export()
        sheet = load_workbook(self.download(export))["Мероприятия"]
        self.assertEqual((sheet["H2"].value, sheet["J2"].value), ("30.09.2026", "Нет"))
        word = self.request_export("docx")
        document = Document(self.download(word))
        self.assertTrue(any("Нет · 2 дн." == cell.text for table in document.tables
                            for row in table.rows for cell in row.cells))
