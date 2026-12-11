from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION_START
from docx.oxml.ns import qn
from openpyxl import Workbook, load_workbook

from apps.core.tests.form_client import FormClient
from apps.audit.models import AuditLog
from apps.core.enums import ExecutionStatus, Half, JobStatus, Role, TargetType
from apps.core.jobs import Job, run_job
from apps.core.tests.factories import (
    make_assignee, make_attachment, make_attachments, make_department, make_event, make_event_reports,
    make_export, make_job, make_period, make_report, make_user,
)
from apps.core.tests.state import persisted_state
from apps.exports.archive import zip_component
from apps.exports.excel import SafeCell
from apps.exports.models import Export
from apps.exports.services import available_exports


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
    client_class = FormClient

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
        cls.upload = make_attachment(cls.report, original_name="Приказ.pdf")
        make_attachment(cls.report, original_name="Удалён.pdf", deleted_at=timezone.now())

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=self.root))
        path = self.root / self.upload.path
        path.parent.mkdir(parents=True)
        path.write_bytes(b"%PDF-1.4")

    def request_export(self, form="xlsx", user=None, **filters):
        user = user or self.dsk
        self.client.force_login(user)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("exports"), {
                "format": form, "start": "2026-09-30", "end": "2026-10-01", **filters,
            })
        export = Export.objects.filter(user=user).latest("pk")
        self.assertRedirects(response, reverse("exports", query={"queued": export.pk}))
        return export

    def download(self, export):
        response = self.client.get(reverse("export_download", args=[export.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn("attachment", response["Content-Disposition"])
        return BytesIO(b"".join(response.streaming_content))

    def test_excel_includes_overlapping_periods_and_escapes_text(self):
        official = make_user(role=Role.OFFICIAL, patronymic="Петровна")
        make_assignee(self.event, official)
        export = self.request_export(department=self.department.pk, direction=self.event.direction_id)
        self.assertEqual(export.status, JobStatus.DONE, export.error)
        self.assertEqual(Job.objects.get().status, JobStatus.DONE)
        self.assertTrue(AuditLog.objects.filter(action="export", user=self.dsk, subject_id=str(export.pk)).exists())
        book = load_workbook(self.download(export))
        self.assertEqual(book.sheetnames, ["Сводка", "Мероприятия", "Департаменты", "Доказательства", "Обмен"])
        sheet = book["Мероприятия"]
        self.assertEqual(sheet.max_row, 3)
        for key, value in (("A2", "'+1.1"), ("C2", "'=1+2"), ("L2", "'@Комментарий ДСК")):
            self.assertEqual((sheet[key].value, sheet[key].data_type), (value, "s"))
        for key, value in (("E2", 2500000), ("F2", 1812500), ("G2", 72.5)):
            self.assertEqual((sheet[key].value, sheet[key].data_type), (value, "n"))
        self.assertEqual(sheet["D2"].value, f"{self.department}, {official}")
        self.assertEqual(sheet.freeze_panes, "A2")
        self.assertEqual(book["Доказательства"].max_row, 2)
        filtered = self.request_export(status=ExecutionStatus.PARTIAL)
        self.assertEqual(load_workbook(self.download(filtered))["Мероприятия"].max_row, 2)

    def test_worker_query_counts_stay_fixed_across_streaming_chunks(self):
        def count_worker_queries(kind, attachment_count):
            export = make_export(self.dsk, format=kind, filters={"start": "2026-09-30", "end": "2026-10-01"})
            job = make_job(name="generate_export", payload={"export_id": export.pk})
            with self.captureOnCommitCallbacks(execute=True), CaptureQueriesContext(connection) as queries:
                run_job(job.pk)
            export.refresh_from_db()
            self.assertEqual(export.status, JobStatus.DONE, export.error)
            self.assertEqual(export.attachment_sources.count(), attachment_count)
            return len(queries)

        formats = ("xlsx", "zip")
        small = {kind: count_worker_queries(kind, 1) for kind in formats}
        make_event_reports(500, direction=self.event.direction, created_by=self.dsk, period=self.period1)
        for attachment in make_attachments(self.report, (f"Документ {index}.pdf" for index in range(449))):
            (self.root / attachment.path).write_bytes(b"%PDF-1.4")
        for kind in formats:
            with self.subTest(format=kind):
                self.assertEqual(count_worker_queries(kind, 450), small[kind])

    def test_word_and_zip_contain_selected_evidence(self):
        word = self.request_export("docx", self.leader, department=self.department.pk)
        self.assertEqual(word.status, JobStatus.DONE, word.error)
        document = Document(self.download(word))
        self.assertAlmostEqual(document.sections[0].page_width.mm, 210, places=1)
        self.assertEqual(document.sections[1].orientation, WD_ORIENT.LANDSCAPE)
        self.assertEqual(document.sections[1].start_type, WD_SECTION_START.NEW_PAGE)
        self.assertAlmostEqual(document.sections[1].page_width.mm, 297, places=1)
        self.assertEqual(document.styles["Normal"].font.name, "Times New Roman")
        self.assertEqual(document.styles["Normal"].font.size.pt, 14)
        for name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
            style = document.styles[name]
            self.assertEqual(style.font.name, "Times New Roman")
            self.assertEqual(style.font.size.pt, 14)
            self.assertTrue(style.font.bold)
            self.assertEqual(str(style.font.color.rgb), "000000")
            self.assertIsNone(style.font.color.theme_color)
        self.assertIsNone(document.styles["Title"].element.pPr.find(qn("w:pBdr")))
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
        self.assertTrue(all(paragraph.strip() for paragraph in paragraphs))
        section_end, = document._element.xpath("./w:body/w:p[w:pPr/w:sectPr]")
        self.assertTrue(section_end.xpath("./w:r/w:t")[0].text.startswith("Сформировано "))
        self.assertIn(self.department.name, paragraphs)
        self.assertIn(self.period1.option_label, paragraphs)
        self.assertIn(self.period2.option_label, paragraphs)
        self.assertIn("1. Сводка", paragraphs)
        self.assertIn("Руководитель ДСК ____________________ ФИО", paragraphs)
        self.assertIn("Дата ____________________", paragraphs)
        footer = document.sections[0].footer.paragraphs[0]
        self.assertEqual([field.get(qn("w:instr")) for field in footer._p.findall(qn("w:fldSimple"))],
                         ["PAGE", "NUMPAGES"])
        for table in document.tables:
            properties = table._tbl.tblPr
            self.assertIsNone(properties.find(qn("w:tblStyle")))
            borders = properties.find(qn("w:tblBorders"))
            self.assertIsNotNone(borders)
            for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
                border = borders.find(qn(f"w:{edge}"))
                self.assertIsNotNone(border, edge)
                self.assertEqual((border.get(qn("w:val")), border.get(qn("w:color"))), ("single", "000000"))
            self.assertIsNotNone(table.rows[0]._tr.trPr.find(qn("w:tblHeader")))
            for cell in table.rows[0].cells:
                self.assertTrue(cell.paragraphs[0].runs[0].bold)
                self.assertEqual(cell._tc.tcPr.find(qn("w:shd")).get(qn("w:fill")), "E7E7E7")
            for row in table.rows:
                for cell in row.cells:
                    self.assertEqual(cell.paragraphs[0].style.font.size.pt, 12)
                    self.assertEqual(cell.paragraphs[0].style.paragraph_format.line_spacing, 1.0)
        self.assertTrue(any(f"ID {self.upload.pk}" in line for line in paragraphs))
        self.assertTrue(any(self.event.strategic_plan.title in paragraph.text for paragraph in document.paragraphs))
        self.assertTrue(any("Приказ.pdf" in paragraph.text for paragraph in document.paragraphs))
        self.assertTrue(any(cell.text == "ИСПОЛНЕНО" for table in document.tables
                            for row in table.rows for cell in row.cells))
        result = self.request_export("zip")
        self.assertEqual(result.status, JobStatus.DONE, result.error)
        with ZipFile(self.download(result)) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            self.assertIn("report.xlsx", archive.namelist())
            path = next(name for name in archive.namelist() if name != "report.xlsx")
            self.assertEqual(len(PurePosixPath(path).parts), 4)
            self.assertTrue(path.endswith("/2026-I/1_Приказ.pdf"))
            self.assertEqual(archive.read(path), b"%PDF-1.4")

    def test_multi_period_tables_distinguish_events_from_report_obligations(self):
        missing = make_event(direction=self.event.direction, created_by=self.dsk)
        make_assignee(missing, self.department)
        make_report(missing, self.period1)
        headers = (
            "Мероприятий", "Сохранённых отчётов", "Отчёты не созданы", "ИСПОЛНЕНО", "ЧАСТИЧНО ИСПОЛНЕНО",
            "В РАБОТЕ", "НЕ ИСПОЛНЕНО", "Не оценено",
        )
        with patch("apps.reports.deadlines.DeadlineResolver.local_date", return_value=date(2026, 12, 1)):
            book = load_workbook(self.download(self.request_export()))
            document = Document(self.download(self.request_export("docx")))
        for name in ("Сводка", "Департаменты"):
            with self.subTest(sheet=name):
                header, row = list(book[name].values)[-2:]
                self.assertEqual(header[1:9], headers)
                self.assertEqual(row[1:9], (2, 3, 1, 1, 1, 0, 0, 1))
                self.assertEqual(row[2], sum(row[4:9]))

        table = document.tables[1]
        header, row = (tuple(cell.text for cell in entry.cells) for entry in table.rows)
        self.assertEqual(header[1:9], headers)
        self.assertEqual(row[1:9], ("2", "3", "1", "1", "1", "0", "0", "1"))
        self.assertEqual(int(row[2]), sum(map(int, row[4:9])))
        kpis = {row[0]: row[1] for row in list(book["Сводка"].values)[:9]}
        self.assertEqual((kpis["Сохранённые отчёты"], kpis["Отчёты не созданы"]), (3, 1))
        kpis = {entry.cells[0].text: entry.cells[1].text for entry in document.tables[0].rows}
        self.assertEqual((kpis["Сохранённые отчёты"], kpis["Отчёты не созданы"]), ("3", "1"))

    def test_dashboard_and_excel_share_kpis_for_filtered_period_with_missing_report(self):
        missing = make_event(direction=self.event.direction, created_by=self.dsk)
        make_assignee(missing, self.department)
        self.client.force_login(self.dsk)
        filters = {"plan_year": 2026, "year": 2026, "department": self.department.pk,
                   "direction": self.event.direction_id}
        today = date(2026, 10, 3)
        with patch("apps.reports.deadlines.DeadlineResolver.local_date", return_value=today):
            dashboard = self.client.get(reverse("home"), filters | {"period": self.period1.pk})
            export = self.request_export(**(filters | {"start": "2026-01-01", "end": "2026-09-30"}))
        workbook = load_workbook(self.download(export))
        kpis = [(str(label), value) for label, value, _ in dashboard.context["summary"].kpis()]
        self.assertEqual([row[:2] for row in list(workbook["Сводка"].values)[1:1 + len(kpis)]], kpis)
        self.assertEqual(dict(kpis)["Всего мероприятий"], 2)
        self.assertEqual(dict(kpis)["Просрочено"], 2)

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
        secure = FormClient(enforce_csrf_checks=True)
        secure.force_login(self.leader)
        self.assertEqual(secure.post(reverse("exports"), {}).status_code, 403)
        self.client.force_login(self.dsk)
        self.assertEqual(self.client.post(url).status_code, 405)
        for _ in range(4):
            self.assertEqual(self.client.post(reverse("exports"), {}).status_code, 200)
        before = persisted_state(Export, root=self.root)
        self.assertContains(self.client.post(reverse("exports"), {
            "format": "xlsx", "start": "2026-09-30", "end": "2026-10-01",
        }), "Слишком много запросов", status_code=429)
        self.assertEqual(persisted_state(Export, root=self.root), before)

    def test_zip_overflow_is_a_visible_failure(self):
        with override_settings(EXPORT_ZIP_MAX_BYTES=100):
            export = self.request_export("zip")
        self.assertEqual(export.status, JobStatus.FAILED)
        self.assertIn("допустимый размер ZIP", export.error)
        self.assertEqual(export.path, "")
        self.assertFalse(list(self.root.glob("exports/*/*.zip")))

    def test_zip_preflights_stored_attachment_total_before_building_workbook(self):
        from unittest.mock import patch

        with (override_settings(EXPORT_ZIP_MAX_BYTES=self.upload.size - 1),
              patch("apps.exports.excel.ExcelReportBuilder.build") as workbook):
            export = self.request_export("zip")
        workbook.assert_not_called()
        self.assertEqual(export.status, JobStatus.FAILED)
        self.assertIn("допустимый размер ZIP", export.error)
        self.assertFalse(export.sources_recorded)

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
        export.sources_recorded = False
        export.save(update_fields=["sources_recorded"])
        self.assertEqual(self.client.get(reverse("export_download", args=[export.pk])).status_code, 404)
        self.assertContains(self.client.get(reverse("exports")), "Сформируйте выгрузку заново.")

    def test_generated_export_with_empty_source_scope_is_downloadable(self):
        export = self.request_export(direction=make_event().direction_id, year=2019)
        self.assertTrue(export.sources_recorded)
        self.assertFalse(export.event_sources.exists())
        self.assertFalse(export.attachment_sources.exists())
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
                                                   query={"period": self.period1.pk})), "Сдан с опозданием")
        export = self.request_export()
        sheet = load_workbook(self.download(export))["Мероприятия"]
        self.assertEqual((sheet["H2"].value, sheet["J2"].value), ("30.09.2026", "Нет"))
        word = self.request_export("docx")
        document = Document(self.download(word))
        self.assertTrue(any(cell.text == "Нет · 2 дня" for table in document.tables
                            for row in table.rows for cell in row.cells))


    def test_zip_uses_distinct_folders_and_indexes_actual_paths(self):
        for code, content in (("A/B", b"%PDF-1.4 one"), ("A:B", b"%PDF-1.4 two")):
            event = make_event(direction=self.event.direction, code=code)
            report = make_report(event, self.period1)
            attachment = make_attachment(report, original_name="Одинаковый.pdf", size=len(content))
            path = self.root / attachment.path
            path.parent.mkdir(parents=True)
            path.write_bytes(content)
        export = self.request_export("zip")
        with ZipFile(self.download(export)) as archive:
            sheet = load_workbook(BytesIO(archive.read("report.xlsx")))["Доказательства"]
            self.assertEqual(sheet["G1"].value, "Путь в ZIP")
            paths = {cells[0]: cells[-1] for cells in sheet.iter_rows(min_row=2, values_only=True)}
            self.assertNotEqual(PurePosixPath(paths["A/B"]).parent, PurePosixPath(paths["A:B"]).parent)
            self.assertEqual(set(paths.values()), set(archive.namelist()) - {"report.xlsx"})
            self.assertEqual(archive.read(paths["A/B"]), b"%PDF-1.4 one")
            self.assertEqual(archive.read(paths["A:B"]), b"%PDF-1.4 two")

    def test_list_batches_live_source_checks_for_the_page(self):
        export = self.request_export()
        copies = [
            make_export(self.dsk, status=JobStatus.DONE, path=export.path, sources_recorded=True)
            for _ in range(8)
        ]
        for copied in copies:
            for source in export.event_sources.all():
                copied.event_sources.create(event_id=source.event_id)
            for source in export.attachment_sources.all():
                copied.attachment_sources.create(attachment_id=source.attachment_id)
        for exports in ([export], [export, *copies]):
            with self.assertNumQueries(1):
                self.assertEqual(available_exports(self.dsk, exports), {item.pk for item in exports})
        (self.root / export.path).unlink()
        self.assertContains(self.client.get(reverse("exports")), "Сформируйте выгрузку заново.", count=9)

    def test_invalidated_export_is_regenerated_with_saved_filters_and_owner_only(self):
        export = self.request_export(direction=self.event.direction_id, status=ExecutionStatus.DONE)
        original_url = reverse("export_download", args=[export.pk])
        regenerate = reverse("export_regenerate", args=[export.pk])
        self.assertContains(self.client.get(reverse("exports")), original_url)
        self.upload.deleted_at = timezone.now()
        self.upload.save(update_fields=["deleted_at"])
        response = self.client.get(reverse("exports"))
        self.assertContains(response, "Сформируйте выгрузку заново.")
        self.assertContains(response, regenerate)
        self.assertNotContains(response, original_url)
        self.assertEqual(self.client.get(regenerate).status_code, 405)
        secure = FormClient(enforce_csrf_checks=True)
        secure.force_login(self.dsk)
        self.assertEqual(secure.post(regenerate).status_code, 403)
        for user, code in ((self.leader, 404), (self.staff, 403)):
            with self.subTest(user=user.email):
                self.client.force_login(user)
                before = persisted_state(Export, root=self.root)
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.post(regenerate, {"format": "zip", "start": "2026-01-01", "end": "2026-12-31"})
                self.assertNotContains(response, self.event.title, status_code=code)
                self.assertEqual(persisted_state(Export, root=self.root), before)
        self.client.force_login(self.dsk)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(regenerate, {"format": "zip", "start": "2000-01-01", "user": self.leader.pk})
        replacement = Export.objects.latest("pk")
        self.assertRedirects(response, reverse("exports", query={"queued": replacement.pk}))
        self.assertEqual((replacement.user, replacement.format, replacement.filters),
                         (self.dsk, export.format, export.filters))
        self.assertEqual(replacement.status, JobStatus.DONE)
        self.assertFalse(replacement.attachment_sources.exists())
        self.assertEqual(AuditLog.objects.get(action="export", subject_id=replacement.pk).changes["previous_export_id"],
                         export.pk)
        self.download(replacement)
        for _ in range(3):
            self.assertEqual(self.client.post(reverse("exports"), {}).status_code, 200)
        self.assertContains(self.client.post(regenerate), "Слишком много запросов", status_code=429)

    def test_failed_export_can_be_retried_from_its_row(self):
        failed = make_export(self.dsk, format="xlsx", status=JobStatus.FAILED,
                             filters={"start": "2026-09-30", "end": "2026-10-01"}, error="Ошибка выгрузки")
        self.client.force_login(self.dsk)
        listing = self.client.get(reverse("exports"))
        self.assertContains(listing, "Повторить выгрузку")
        self.assertContains(listing, 'scope="row"')
        self.assertContains(listing, 'aria-label="Мои выгрузки" tabindex="0"')
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("export_regenerate", args=[failed.pk]), follow=True)
        replacement = Export.objects.latest("pk")
        self.assertNotEqual(replacement.pk, failed.pk)
        self.assertEqual(replacement.filters, failed.filters)
        self.assertContains(response, "Выгрузка поставлена в очередь.")
        self.assertContains(response, f'href="#export-{replacement.pk}"')

    @override_settings(JOBS_EAGER=False)
    def test_job_excludes_event_and_evidence_deleted_after_enqueue(self):
        from apps.core.jobs import run_job

        deleted = make_event(direction=self.event.direction, code="PRIVATE-CODE-42", title="Чужой отчёт 42")
        deleted_attachment = make_attachment(make_report(deleted, self.period1), original_name="Скрытый-42.pdf")
        kept_content = b"%PDF-evidence-kept"
        kept = make_attachment(self.report, original_name="Оставить.pdf", size=len(kept_content))
        for attachment, contents in ((deleted_attachment, b"%PDF-deleted-event-private"),
                                     (self.upload, b"%PDF-deleted-attachment-private"), (kept, kept_content)):
            path = self.root / attachment.path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents)
        export = self.request_export("zip")
        self.assertEqual(export.status, JobStatus.QUEUED)
        deleted.deleted_at = self.upload.deleted_at = timezone.now()
        deleted.save(update_fields=["deleted_at"])
        self.upload.save(update_fields=["deleted_at"])
        run_job(Job.objects.get().pk)
        export.refresh_from_db()
        self.assertEqual(export.status, JobStatus.DONE, export.error)
        self.assertEqual(list(export.event_sources.values_list("event_id", flat=True)), [self.event.pk])
        self.assertEqual(list(export.attachment_sources.values_list("attachment_id", flat=True)), [kept.pk])
        with ZipFile(self.download(export)) as archive:
            evidence = [name for name in archive.namelist() if name != "report.xlsx"]
            self.assertEqual(len(evidence), 1)
            self.assertEqual(archive.read(evidence[0]), kept_content)
            book = load_workbook(BytesIO(archive.read("report.xlsx")))
            values = [value for sheet in book for row in sheet.values for value in row]
            for marker in (deleted.code, deleted.title, deleted_attachment.original_name, self.upload.original_name):
                self.assertNotIn(marker, values)
            self.assertIn(kept.original_name, values)

    def test_excel_sanitizes_user_controlled_columns_in_serialized_sheets(self):
        self.department.name = "=департамент"
        self.department.short_name = "+кафедра"
        self.department.save()
        self.event.direction.title = "-направление"
        self.event.direction.save()
        self.event.unit = "\rединица"
        self.event.save()
        self.upload.original_name = "@доказательство.pdf"
        self.upload.uploaded_by = make_user(last_name="=Загрузивший")
        self.upload.save()
        book = load_workbook(self.download(self.request_export()))
        expected = {
            "Мероприятия": {"C2": "'=1+2", "D2": "'=департамент", "L2": "'@Комментарий ДСК",
                            "O2": "'\rединица"},
            "Департаменты": {"A2": "'+кафедра"},
            "Доказательства": {"A2": "'+1.1", "B2": "'@доказательство.pdf", "D2": "'=Загрузивший Мария"},
        }
        summary = book["Сводка"]
        label = next(cell for cell in summary["A"] if cell.value == f"1. {self.event.direction.title}")
        expected["Сводка"] = {label.coordinate: label.value}
        for sheet, cells in expected.items():
            for coordinate, value in cells.items():
                with self.subTest(sheet=sheet, cell=coordinate):
                    cell = book[sheet][coordinate]
                    self.assertEqual((cell.value, cell.data_type), (value, "s"))

    def test_zip_sanitizes_hostile_paths_in_finished_archive(self):
        self.event.code = "../\\.."
        self.event.save()
        self.event.direction.title = "／..\\план"
        self.event.direction.save()
        self.upload.original_name = "/../../" + "ф" * 110 + ".pdf"
        self.upload.save()
        export = self.request_export("zip")
        with ZipFile(self.download(export)) as archive:
            path, = set(archive.namelist()) - {"report.xlsx"}
            parts = path.split("/")
            self.assertEqual(len(parts), 4)
            for part, limit in zip(parts, (100, 100, 7, 150), strict=True):
                self.assertNotIn(part, {"", ".", ".."})
                self.assertNotIn("\\", part)
                self.assertLessEqual(len(part.encode()), limit)
            self.assertEqual(archive.read(path), b"%PDF-1.4")

    def test_zip_checks_evidence_bytes_even_when_stored_size_is_understated(self):
        from unittest.mock import patch

        from apps.exports.excel import ExcelReportBuilder

        source = self.root / self.upload.path
        source.write_bytes(b"%PDF-" + bytes(8192))
        spreadsheet = b"x" * 4096

        def small_report(builder, data, destination, **kwargs):
            destination.write_bytes(spreadsheet)

        for stored_size in (source.stat().st_size, 1):
            with self.subTest(stored_size=stored_size):
                self.upload.size = stored_size
                self.upload.save(update_fields=["size"])
                with (patch.object(ExcelReportBuilder, "build", small_report),
                      self.settings(EXPORT_ZIP_MAX_BYTES=len(spreadsheet) + 4096)):
                    export = self.request_export("zip")
                self.assertEqual((export.status, export.path, export.sources_recorded), (JobStatus.FAILED, "", False))
                self.assertIn("превысила допустимый размер ZIP", export.error)
                self.assertEqual([p for p in self.root.rglob("*") if p.is_file()], [source])
                self.assertFalse(list(self.root.rglob("*.work")))

    def test_zip_cleans_workspace_if_evidence_disappears_after_spreadsheet(self):
        from unittest.mock import patch

        from apps.exports.excel import ExcelReportBuilder

        build = ExcelReportBuilder.build
        source = self.root / self.upload.path

        def build_then_remove(builder, *args, **kwargs):
            build(builder, *args, **kwargs)
            source.unlink()

        with patch.object(ExcelReportBuilder, "build", build_then_remove):
            export = self.request_export("zip")
        self.assertEqual((export.status, export.path, export.sources_recorded), (JobStatus.FAILED, "", False))
        self.assertIn("Подтверждающий документ недоступен", export.error)
        self.assertFalse([p for p in self.root.rglob("*") if p.is_file() or p.name.endswith(".work")])

    def test_owner_cannot_download_missing_or_foreign_path(self):
        export = self.request_export()
        url = reverse("export_download", args=[export.pk])
        foreign = self.root / "exports" / str(self.leader.pk) / "outside.xlsx"
        foreign.parent.mkdir()
        foreign.write_bytes(b"private-export-marker")
        for path in (foreign, self.root / "exports" / str(self.dsk.pk) / "missing.xlsx"):
            with self.subTest(path=path.name):
                export.path = path.relative_to(self.root).as_posix()
                export.save(update_fields=["path"])
                response = self.client.get(url)
                self.assertFalse(response.streaming)
                self.assertNotContains(response, "private-export-marker", status_code=404)
