from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from openpyxl import Workbook

from apps.audit.models import AuditLog
from apps.core.enums import ExecutionStatus, Half, ImportAction, ImportStatus, ReportState, Role, TargetType
from apps.core.jobs import run_job
from apps.core.tests.factories import (
    make_assignee, make_department, make_direction, make_event, make_import_batch, make_period, make_plan, make_report, make_user,
)
from apps.core.tests.workbooks import workbook_rows, workbook_upload
from apps.imports.commit import ImportCommitter
from apps.imports.jobs import import_job
from apps.imports.mapping import ImportMapper
from apps.imports.models import ImportBatch
from apps.imports.preview import ImportPreview
from apps.imports.readers import SPREADSHEET_NS, WordTableReader, open_reader
from apps.plan.models import Event
from apps.reports.models import EventReport
from apps.reports.files import MIME

HEADERS = ["Код", "Название", "Направление", "Исполнители", "Цель", "Единица измерения",
           "Срок", "Факт", "Статус", "Комментарий"]


def change_xlsx_sheet(source, change):
    output = BytesIO()
    with ZipFile(source) as original, ZipFile(output, "w") as amended:
        for name in original.namelist():
            data = original.read(name)
            if name == "xl/worksheets/sheet2.xml":
                sheet = ElementTree.fromstring(data)
                change(sheet)
                data = ElementTree.tostring(sheet)
            amended.writestr(name, data)
    return output


def read_workbook_rows(rows):
    with open_reader(workbook_upload(workbook_rows(rows)), "xlsx") as (reader, source):
        return reader.table(source, 0)


def fixture(kind, rows, prepare=None):
    if kind == "xlsx":
        book = Workbook()
        book.active.title = "Титул"
        book.active.append(["План"])
        selected = book.create_sheet("Отчёт")
        selected.append(["Заголовок отчёта", "2026"])
        for values in [HEADERS, *rows]:
            selected.append(values)
        if prepare:
            prepare(selected)
        return workbook_upload(book, "План.xlsx")
    output = BytesIO()
    document = Document()
    document.add_table(rows=1, cols=1).cell(0, 0).text = "Титул"
    table = document.add_table(rows=0, cols=len(HEADERS))
    for values in [HEADERS, *rows]:
        for cell, value in zip(table.add_row().cells, values, strict=True):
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
        cls.default_workbook = fixture("xlsx", [cls.row]).read()

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=Path(temporary.name)))
        self.client.force_login(self.dsk)

    def upload(self, kind="xlsx", rows=None, prepare=None):
        if kind == "xlsx" and rows is None and prepare is None:
            upload = SimpleUploadedFile("План.xlsx", self.default_workbook, content_type=MIME[kind])
        else:
            upload = fixture(kind, [self.row] if rows is None else rows, prepare)
        response = self.client.post(reverse("imports"), {"file": upload})
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].errors)
        batch = ImportBatch.objects.latest("pk")
        url = reverse("import_mapping", args=[batch.pk])
        self.assertEqual(response.url, url)
        step = self.client.get(url)
        self.assertContains(step, "Выбрать таблицу")
        return batch, f"{url}?table=1"

    def map_batch(self, batch, url):
        mapping = self.client.get(url)
        self.assertContains(mapping, "Сохранить сопоставление")
        initial = mapping.context["form"].initial
        response = self.client.post(url, initial | {"plan": self.direction.strategic_plan_id, "period": self.period.pk})
        self.assertRedirects(response, reverse("import_mapping", args=[batch.pk]), fetch_redirect_response=False)
        batch.refresh_from_db()

    def generate(self, batch):
        return self.client.post(reverse("import_generate_preview", args=[batch.pk]),
                                {"mapping_key": batch.summary["mapping_key"]})

    def preview(self, batch, url):
        self.map_batch(batch, url)
        response = self.generate(batch)
        target = reverse("import_preview", args=[batch.pk])
        self.assertRedirects(response, target)
        batch.refresh_from_db()
        return target

    def assert_conflicted_preview(self, batch, target):
        before = self.import_state()
        response = self.client.post(target, {"preview_key": batch.summary["preview_key"], "apply_statuses": "on"})
        self.assertContains(response, "Данные изменились после предпросмотра. Сформируйте предпросмотр заново.")
        self.assertEqual(self.import_state(), before)

    def test_report_revision_change_rejects_entire_batch_without_state_change(self):
        event = make_event(direction=self.direction, code=self.row[0])
        report = make_report(event, self.period)
        batch, url = self.upload(rows=[self.row, ["НОВОЕ", *self.row[1:]]])
        target = self.preview(batch, url)
        self.assertEqual(batch.rows.first().parsed["report_version"], {"pk": report.pk, "revision": report.revision})
        report.executor_comment = "Новый черновик"
        report.save(update_fields=["executor_comment"])
        self.assert_conflicted_preview(batch, target)

    def test_errors_only_and_counts_are_reported_after_background_apply(self):
        bad_row = ["ERR-10", "Строка с ошибкой", 1, "Неизвестный департамент", *self.row[4:]]
        batch, mapping = self.upload(rows=[self.row, bad_row])
        target = self.preview(batch, mapping)
        self.assertContains(self.client.get(target), "Будет применено 1, пропущено 1.")
        errors = self.client.get(target, {"errors": "1"})
        self.assertEqual([row.row_number for row in errors.context["page"]], [4])
        self.assertContains(errors, "Только ошибки")
        with self.settings(JOBS_EAGER=False, STRATMONITOR=settings.STRATMONITOR | {"import_queue_threshold": 1}):
            waiting = self.client.post(target, {"preview_key": batch.summary["preview_key"]})
        self.assertRedirects(waiting, reverse("import_wait", args=[batch.pk]))
        live = reverse("import_work_status", args=[batch.pk])
        self.assertContains(self.client.get(waiting.url), f'data-import-wait="{live}" role="status"')
        self.assertIsNone(self.client.get(live).json()["destination"])
        batch.refresh_from_db()
        run_job(import_job(batch).pk)
        self.assertEqual(self.client.get(live).json(), {"status": "Импорт применён.", "destination": target})
        result = self.client.get(target)
        self.assertContains(result, "Результат импорта")
        self.assertContains(result, "Применено 1, пропущено 1.")
        self.client.force_login(make_user(role=Role.DSK))
        self.assertEqual(self.client.get(live).status_code, 404)

    def test_import_throttle_has_retry_window_and_returns_to_current_step(self):
        batch, mapping = self.upload()
        target = self.preview(batch, mapping)
        for _ in range(2):
            self.client.post(target, {})
        response = self.client.post(target, {})
        self.assertContains(response, "Повторите попытку через", status_code=429)
        self.assertContains(response, "выберите его повторно", status_code=429)
        self.assertContains(response, f'href="{target}"', status_code=429)
        self.assertGreater(int(response["Retry-After"]), 0)

    def test_report_appearing_after_preview_is_a_conflict(self):
        event = make_event(direction=self.direction, code=self.row[0])
        batch, url = self.upload()
        target = self.preview(batch, url)
        self.assertEqual(batch.rows.get().parsed["report_version"], "absent")
        make_report(event, self.period)
        self.assert_conflicted_preview(batch, target)

    def test_period_closed_after_preview_rejects_plan_only_batch(self):
        batch, url = self.upload(rows=[self.row[:7]])
        target = self.preview(batch, url)
        self.period.closed_at = timezone.now()
        self.period.save(update_fields=["closed_at"])
        self.assert_conflicted_preview(batch, target)

    def test_direction_moved_to_another_plan_after_preview_rejects_batch(self):
        batch, url = self.upload()
        target = self.preview(batch, url)
        self.direction.strategic_plan = make_plan()
        self.direction.save(update_fields=["strategic_plan"])
        self.assert_conflicted_preview(batch, target)

    def test_import_commit_rechecks_actor_loaded_before_role_change(self):
        batch, url = self.upload()
        target = self.preview(batch, url)
        request = RequestFactory().post(target)
        request.user = self.dsk
        current = type(self.dsk).objects.get(pk=self.dsk.pk)
        current.role = Role.ADMIN
        current.save(update_fields=["role"])
        before = self.import_state()
        with self.assertRaises(PermissionDenied):
            ImportCommitter(request).commit(batch, apply_statuses=True, preview_key=batch.summary["preview_key"])
        self.assertEqual(self.import_state(), before)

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
                                  ("не исполнено", "not_done"), ("+", "done"), ("-", "not_done"),
                                  ("НЕИСПОЛНЕНО", "not_done"), ("не выполнено", "not_done"),
                                  ("выполнено", "done"), ("исполнЁно", "done"), ("частично", "partial"),
                                  ("–", "not_done"), ("—", "not_done"), ("−", "not_done"),
                                  ("в процессе", "in_progress")):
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
        for route in ("import_mapping", "import_preview", "import_generate_preview"):
            self.assertEqual(self.client.get(reverse(route, args=[foreign.pk])).status_code,
                             405 if route == "import_generate_preview" else 404)
            self.assertEqual(self.client.post(reverse(route, args=[foreign.pk])).status_code, 404)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.dsk)
        self.assertEqual(csrf.post(reverse("imports"), {"file": fixture("xlsx", [self.row])}).status_code, 403)
        before = self.import_state()
        bad = SimpleUploadedFile("bad.xlsx", b"%PDF-1.4", content_type=MIME["xlsx"])
        self.assertContains(self.client.post(reverse("imports"), {"file": bad}), "не соответствует формату")
        with override_settings(STRATMONITOR=settings.STRATMONITOR | {"import_max_mb": 0}):
            self.assertContains(self.client.post(reverse("imports"), {"file": fixture("xlsx", [self.row])}),
                                "размером до")
        with (
            override_settings(STRATMONITOR=settings.STRATMONITOR | {"import_max_rows": 2}),
            self.assertRaises(ValidationError),
        ):
            read_workbook_rows([HEADERS, self.row, self.row, self.row])
        self.assertEqual(self.import_state(), before)

    def test_stale_preview_and_rate_limit_have_no_side_effects(self):
        batch, url = self.upload()
        preview = self.preview(batch, url)
        before = self.import_state()
        self.assertContains(self.client.post(preview, {"preview_key": "2fbcd869-8013-43ff-a306-a70dea667806"}),
                            "Предпросмотр изменился.")
        self.assertEqual(self.import_state(), before)
        self.assertFalse(Event.objects.exists())
        self.assertEqual(self.client.post(reverse("imports"), {}).status_code, 200)
        before = self.import_state()
        self.assertContains(self.client.post(reverse("imports"), {"file": fixture("xlsx", [self.row])}),
                            "Слишком много запросов", status_code=429)
        self.assertEqual(self.import_state(), before)

    def test_report_rows_are_skipped_when_submitted_or_accepted(self):
        for state, code in ((ReportState.SUBMITTED, self.row[0]), (ReportState.ACCEPTED, "1.9.8")):
            event = make_event(direction=self.direction, code=code)
            make_report(event, self.period, state=state, actual_value=2, executor_comment="До импорта")
        batch, url = self.upload(rows=[self.row, ["1.9.8", *self.row[1:]]])
        preview = self.preview(batch, url)
        self.assertContains(self.client.get(preview), "недоступен для редактирования", count=2)
        self.assertEqual(list(batch.rows.values_list("action", flat=True)), [ImportAction.SKIP] * 2)
        self.assertContains(self.client.post(preview, {"preview_key": batch.summary["preview_key"],
                                                      "apply_statuses": True}), "Нет строк для применения")
        for report in EventReport.objects.all():
            self.assertEqual((report.actual_value, report.executor_comment), (2, "До импорта"))
            self.assertFalse(report.status_history.exists())

    def test_commit_revalidates_report_state_after_preview(self):
        event = make_event(direction=self.direction, code=self.row[0], target_type=TargetType.PERCENT)
        report = make_report(event, self.period, actual_value=2, executor_comment="До импорта")
        batch, url = self.upload()
        preview = self.preview(batch, url)
        report.state = ReportState.SUBMITTED
        report.save(update_fields=["state"])
        self.assertContains(self.client.post(preview, {"preview_key": batch.summary["preview_key"]}),
                            "Сформируйте предпросмотр заново.")
        report.refresh_from_db()
        self.assertEqual((report.actual_value, report.executor_comment), (2, "До импорта"))

    def test_saved_preview_suppresses_event_values_after_deletion(self):
        event = make_event(direction=self.direction, code=self.row[0], title="Скрытое название мероприятия")
        batch, url = self.upload(rows=[[event.code, None, None, None, None, None, None, *self.row[7:]]])
        preview = self.preview(batch, url)
        self.assertContains(self.client.get(preview), event.title)
        event.deleted_at = timezone.now()
        event.save(update_fields=["deleted_at"])
        response = self.client.get(preview)
        self.assertNotContains(response, event.title)
        self.assertNotContains(response, "Код недоступен")
        row = response.context["page"].object_list[0]
        self.assertIsNone(row.parsed.get("event"))

    def test_hidden_deleted_and_unused_codes_have_the_same_preview_outcome(self):
        hidden = make_event(direction=self.direction, title="Скрытое название")
        deleted = make_event(direction=self.direction, code=self.row[0], deleted_at=timezone.now())
        self.assertEqual(deleted.archived_code, self.row[0])
        self.assertNotEqual(deleted.code, self.row[0])
        raw = dict(code=hidden.code, title="Строка файла", direction="1",
                   executors=self.dept.short_name, deadline="30.09.2026")
        rows = ImportPreview(make_user(), self.direction.strategic_plan).rows(
            (index, raw | {"code": code}) for index, code in enumerate((hidden.code, self.row[0], "1.0.11"), 2)
        )
        self.assertEqual([(row.action, row.errors, row.parsed.get("event")) for row in rows],
                         [(ImportAction.CREATE, [], None)] * 3)
        batch, url = self.upload()
        preview = self.preview(batch, url)
        self.assertRedirects(self.client.post(preview, {"preview_key": batch.summary["preview_key"]}), preview)
        self.assertTrue(Event.objects.visible_to(self.dsk).filter(code=self.row[0], direction=self.direction).exists())
        deleted.refresh_from_db()
        self.assertEqual(deleted.archived_code, self.row[0])

    def test_stale_mapping_form_cannot_overwrite_newer_mapping(self):
        batch, url = self.upload()
        initial = self.client.get(url).context["form"].initial | {
            "plan": self.direction.strategic_plan_id, "period": self.period.pk,
        }
        self.assertEqual(self.client.post(url, initial).status_code, 302)
        batch.refresh_from_db()
        saved = batch.summary.copy(), batch.mapping.copy()
        stale = initial | {"period": make_period(half=Half.SECOND).pk}
        response = self.client.post(url, stale, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"error": "Сопоставление изменилось. Откройте его заново."})
        batch.refresh_from_db()
        self.assertEqual((batch.summary, batch.mapping), saved)

    def test_mapping_get_and_head_do_not_consume_commit_budget(self):
        batch, url = self.upload()
        preview = self.preview(batch, url)
        self.assertContains(self.client.get(url), "Сохранить сопоставление")
        self.assertEqual(self.client.head(url).status_code, 200)
        self.assertContains(self.client.get(url), "Сохранить сопоставление")
        self.assertContains(self.client.get(url), "Слишком много запросов", status_code=429)
        self.assertEqual(self.client.post(preview, {"preview_key": batch.summary["preview_key"]}).status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportStatus.COMMITTED)

    def test_mapped_and_failed_states_are_visible_and_persisted(self):
        batch, url = self.upload(rows=[])
        self.map_batch(batch, url)
        self.assertEqual(batch.status, ImportStatus.MAPPED)
        self.assertContains(self.client.get(reverse("imports")), "Столбцы сопоставлены")
        self.assertContains(self.client.get(reverse("import_mapping", args=[batch.pk])), "Сформировать предпросмотр")
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.dsk)
        self.assertEqual(csrf.post(reverse("import_generate_preview", args=[batch.pk]),
                                   {"mapping_key": batch.summary["mapping_key"]}).status_code, 403)
        response = self.generate(batch)
        self.assertRedirects(response, reverse("import_mapping", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportStatus.FAILED)
        self.assertIn("не содержит строк данных", batch.summary["error"])
        self.assertContains(self.client.get(reverse("imports")), "Ошибка")
        self.assertFalse(batch.rows.exists())

    def test_percent_formats_and_localized_numeric_text_survive_commit(self):
        def prepare(sheet):
            for coordinate in ("E3", "H3"):
                sheet[coordinate].number_format = "0.00%"
            for coordinate in ("E5", "H5"):
                sheet[coordinate].number_format = r"0.00\%"

        rows = [
            ["P1", "Процент Excel", 1, "Наука", 1.25, "%", "30.09.2026", 1.205],
            ["P2", "Строки", 1, "Наука", "1 234,50 ‰", "‰", "30.09.2026", "12,5 ‰"],
            ["P3", "Процент текстом", 1, "Наука", 1.25, "чел.", "30.09.2026", 1.2],
            ["P4", "Процент текстом", 1, "Наука", "125,50 %", "%", "30.09.2026", "1 234,5 %"],
            ["P5", "Литерал процента", 1, "Наука", "10", "%", "30.09.2026", "12,5 ‰"],
        ]
        batch, url = self.upload(rows=rows, prepare=prepare)
        preview = self.preview(batch, url)
        parsed = list(batch.rows.values_list("parsed", flat=True))
        self.assertEqual([(Decimal(row["target"]), Decimal(row["actual"])) for row in parsed[:4]], [
            (Decimal("125"), Decimal("120.5")), (Decimal("1234.50"), Decimal("12.5")),
            (Decimal("1.25"), Decimal("1.2")), (Decimal("125.50"), Decimal("1234.5")),
        ])
        self.assertEqual(batch.rows.last().action, ImportAction.SKIP)
        self.assertEqual(self.client.post(preview, {"preview_key": batch.summary["preview_key"]}).status_code, 302)
        results = EventReport.objects.order_by("event__code").values_list("event__target_value", "actual_value")
        self.assertEqual(list(results), [(Decimal(row["target"]), Decimal(row["actual"])) for row in parsed[:4]])

    def test_xlsx_carries_values_only_within_explicit_merges(self):
        def prepare(sheet):
            sheet.merge_cells("C3:C4")
            sheet.merge_cells("D3:D4")

        rows = [[f"M{i}", f"Мероприятие {i}", 1 if i == 1 else None, "Наука" if i == 1 else None,
                 None, None, "30.09.2026"] for i in range(1, 4)]
        batch, url = self.upload(rows=rows, prepare=prepare)
        self.preview(batch, url)
        first, second, third = batch.rows.all()
        self.assertEqual([first.action, second.action, third.action],
                         [ImportAction.CREATE, ImportAction.CREATE, ImportAction.SKIP])
        self.assertEqual(second.raw["executors"], "Наука")
        self.assertEqual(second.raw["direction"], "1")

    def test_word_merged_title_and_omitted_grid_columns(self):
        document = Document()
        table = document.add_table(rows=3, cols=4)
        table.cell(0, 0).merge(table.cell(0, 3)).text = "Объединённый заголовок таблицы"
        for cell, title in zip(table.rows[1].cells, [*HEADERS[:3], ""], strict=True):
            cell.text = title
        last = table.rows[2]
        last.cells[1].text = "Название мероприятия"
        last.cells[2].text = "2"
        for tag, cell in zip(("gridBefore", "gridAfter"), (last._tr.tc_lst[0], last._tr.tc_lst[-1]), strict=True):
            last._tr.remove(cell)
            offset = OxmlElement(f"w:{tag}")
            offset.set(qn("w:val"), "1")
            last._tr.get_or_add_trPr().append(offset)
        parsed = WordTableReader.table(document, 0)
        self.assertEqual(parsed.headers, [*HEADERS[:3], ""])
        self.assertEqual(parsed.rows, [(3, ["", "Название мероприятия", "2", ""])])

    def test_data_limit_counts_only_nonempty_rows_with_separate_header_scan(self):
        # One populated cell makes a data row and keeps the real 5,000-row workbook small.
        data_row = [self.row[0]]
        rows = [HEADERS, *([data_row] * 4999), [], [" "], data_row]
        data = read_workbook_rows(rows).rows
        self.assertEqual(len(data), 5000)
        self.assertEqual(data[-1][0], 5003)
        with self.assertRaisesMessage(ValidationError, "не более 5000 строк"):
            read_workbook_rows([*rows, data_row])
        with override_settings(STRATMONITOR=settings.STRATMONITOR | {"import_max_rows": 1}):
            self.assertEqual(read_workbook_rows([[], [], HEADERS, self.row]).rows[0][0], 4)
        with self.assertRaisesMessage(ValidationError, "не найден заголовок"):
            read_workbook_rows([*([[]] * 5000), HEADERS])

    def test_unknown_status_is_visible_with_checkbox_and_preserved_as_text(self):
        row = [*self.row[:8], "требуется согласование", self.row[9]]
        batch, url = self.upload(rows=[row])
        preview = self.preview(batch, url)
        response = self.client.get(preview)
        self.assertNotContains(response, 'name="apply_statuses"')
        self.assertContains(response, "К подтверждению импорта")
        confirmation = self.client.get(preview, {"confirm": "1"})
        self.assertContains(confirmation, "Применить статусы из файла")
        self.assertNotContains(confirmation, 'aria-label="Строки импорта"')
        self.assertContains(response, "Нераспознанные статусы")
        self.assertContains(response, "Статус не распознан.")
        self.assertEqual(self.client.post(preview, {"preview_key": batch.summary["preview_key"],
                                                  "apply_statuses": "on"}).status_code, 302)
        report = EventReport.objects.get()
        self.assertIn("Статус из файла: требуется согласование", report.executor_comment)
        self.assertIsNone(report.execution_status)

    def test_confirmed_status_only_rows_use_review_without_editing_report_values(self):
        for code, state, status in (
            ("S1", ReportState.SUBMITTED, None), ("S2", ReportState.ACCEPTED, ExecutionStatus.DONE),
        ):
            event = make_event(direction=self.direction, code=code, target_type=TargetType.PERCENT,
                               target_value=15, unit="%")
            make_report(event, self.period, state=state, execution_status=status, actual_value=2,
                        executor_comment="Сохранённый комментарий")
        batch, url = self.upload(rows=[[code, *([None] * 7), "НЕ ВЫПОЛНЕНО"] for code in ("S1", "S2")])
        preview = self.preview(batch, url)
        self.assertContains(self.client.get(preview), "Строка применяется только при подтверждении", count=2)
        self.assertContains(self.client.post(preview, {"preview_key": batch.summary["preview_key"]}),
                            "отметьте «Применить статусы из файла»")
        self.assertFalse(EventReport.objects.filter(status_history__isnull=False).exists())
        self.assertEqual(self.client.post(preview, {"preview_key": batch.summary["preview_key"],
                                                   "apply_statuses": "on"}).status_code, 302)
        for report in EventReport.objects.order_by("event__code"):
            history = report.status_history.get()
            self.assertEqual((report.state, report.execution_status, history.comment),
                             (ReportState.ACCEPTED, ExecutionStatus.NOT_DONE, "Импорт"))
            self.assertEqual(history.reason, "Импорт" if report.event.code == "S2" else "")
            self.assertEqual((report.actual_value, report.executor_comment), (2, "Сохранённый комментарий"))

    def test_docx_bounds_width_spans_and_logical_cell_count(self):
        for setting, limit in (("import_max_columns", 3), ("import_max_cell_span", 2),
                               ("import_max_logical_cells", 12)):
            with self.subTest(setting=setting), override_settings(STRATMONITOR=settings.STRATMONITOR | {setting: limit}):
                document = Document()
                table = document.add_table(rows=4, cols=4)
                for cell, title in zip(table.rows[0].cells, HEADERS[:4], strict=True):
                    cell.text = title
                if setting == "import_max_cell_span":
                    table.cell(1, 0).merge(table.cell(3, 0))
                with self.assertRaisesMessage(ValidationError, "Таблица Word"):
                    WordTableReader.table(document, 0)

    def test_docx_bounds_horizontal_cell_span(self):
        with override_settings(STRATMONITOR=settings.STRATMONITOR | {"import_max_cell_span": 2}):
            document = Document()
            table = document.add_table(rows=2, cols=5)
            for cell, title in zip(table.rows[0].cells, HEADERS[:5], strict=True):
                cell.text = title
            table.cell(1, 0).merge(table.cell(1, 2))
            with self.assertRaisesMessage(ValidationError, "Таблица Word"):
                WordTableReader.table(document, 0)


    def test_oversized_table_records_failure_when_preview_is_generated(self):
        with override_settings(STRATMONITOR=settings.STRATMONITOR | {"import_max_rows": 1}):
            batch, url = self.upload(rows=[self.row, ["Другая строка", *self.row[1:]]])
            self.map_batch(batch, url)
            self.assertEqual(batch.status, ImportStatus.MAPPED)
            self.assertRedirects(self.generate(batch), reverse("import_mapping", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportStatus.FAILED)
        self.assertIn("не более 1 строк данных", batch.summary["error"])

    def test_closed_period_rejects_imports_including_status_review(self):
        self.period.closed_at = timezone.now()
        self.period.save(update_fields=["closed_at"])
        for code in ("C1", "C2"):
            event = make_event(direction=self.direction, code=code)
            make_report(event, self.period, state=ReportState.ACCEPTED, execution_status=ExecutionStatus.DONE,
                        executor_comment="Подтверждённый комментарий")
        status_only = ["C1", *([None] * 7), "В работе"]
        status_with_comment = ["C2", *status_only[1:], "Попытка изменить комментарий"]
        batch, url = self.upload(rows=[status_only, status_with_comment])
        preview = self.preview(batch, url)
        self.assertEqual(list(batch.rows.values_list("action", flat=True)), [ImportAction.SKIP, ImportAction.SKIP])
        self.assertContains(self.client.get(preview), "Отчётный период закрыт.", count=2)
        response = self.client.post(preview, {"preview_key": batch.summary["preview_key"], "apply_statuses": "on"})
        self.assertContains(response, "Данные изменились после предпросмотра. Сформируйте предпросмотр заново.")
        self.assertEqual(EventReport.objects.filter(execution_status=ExecutionStatus.DONE).count(), 2)

    def test_review_only_import_rejects_plan_changes_and_never_writes_identical_plan_values(self):
        events = [make_event(direction=self.direction, code=code, target_type=TargetType.PERCENT,
                             title="Исходное название", target_value=Decimal("10"), unit="чел.")
                  for code in ("SAFE", "TITLE", "TARGET", "DEADLINE", "ASSIGNEES")]
        for event in events:
            make_assignee(event, self.dept, is_lead=True)
            make_report(event, self.period, state=ReportState.ACCEPTED, execution_status=ExecutionStatus.DONE)
        before = list(Event.objects.order_by("pk").values())
        assignments = [list(event.assignees.order_by("pk").values()) for event in events]
        complete = [events[0].code, events[0].title, self.direction.number, self.dept.short_name,
                    "10,0", "чел.", events[0].deadline.isoformat(), None, "В работе"]
        changed_rows = [
            ["TITLE", "Изменённое название", *complete[2:]],
            ["TARGET", *complete[1:4], "25", *complete[5:]],
            ["DEADLINE", *complete[1:6], "2026-11-15", *complete[7:]],
            ["ASSIGNEES", *complete[1:3], "Иванова Елена", *complete[4:]],
        ]
        batch, url = self.upload(rows=[complete, *changed_rows])
        preview = self.preview(batch, url)
        self.assertContains(self.client.get(preview), "не может изменять мероприятие или исполнителей", count=4)
        self.assertRedirects(self.client.post(preview, {
            "preview_key": batch.summary["preview_key"], "apply_statuses": True,
        }), preview)
        self.assertEqual(list(Event.objects.order_by("pk").values()), before)
        self.assertEqual([list(event.assignees.order_by("pk").values()) for event in events], assignments)
        self.assertEqual(events[0].reports.get().execution_status, ExecutionStatus.IN_PROGRESS)
        self.assertTrue(all(event.reports.get().execution_status == ExecutionStatus.DONE for event in events[1:]))

    def test_xlsx_layout_is_bounded_before_openpyxl_iterates_cells(self):
        def change_dimension(sheet, reference):
            sheet.find(f"{SPREADSHEET_NS}dimension").set("ref", reference)

        def move_cell(sheet):
            sheet.find(f".//{SPREADSHEET_NS}c[@r='J3']").set("r", "XFD3")

        def move_row(sheet):
            sheet.find(f".//{SPREADSHEET_NS}row[@r='3']").set("r", "10001")

        for label, edit, prepare in (
            ("declared rows", lambda sheet: change_dimension(sheet, "A1:J10001"), None),
            ("declared columns", lambda sheet: change_dimension(sheet, "A1:XFD3"), None),
            ("sparse logical cells", lambda sheet: change_dimension(sheet, "A1:IV1000"), None),
            ("actual cell", move_cell, None),
            ("actual row", move_row, None),
            ("vertical merge", lambda sheet: change_dimension(sheet, "A1:J3"), lambda sheet: sheet.merge_cells("A4:A104")),
            ("horizontal merge", lambda sheet: change_dimension(sheet, "A1:J3"), lambda sheet: sheet.merge_cells("A4:CW4")),
        ):
            with self.subTest(label=label):
                source = change_xlsx_sheet(fixture("xlsx", [self.row], prepare), edit)
                with (
                    open_reader(source, "xlsx") as (reader, book),
                    patch.object(book.worksheets[1], "iter_rows") as iteration,
                ):
                    for headers_only in (True, False):
                        with self.assertRaisesMessage(ValidationError, "Лист Excel превышает допустимые размеры"):
                            reader.table(book, 1, headers_only=headers_only)
                    iteration.assert_not_called()

    def test_mapping_and_preview_use_same_xlsx_layout_limit(self):
        batch, url = self.upload()
        self.map_batch(batch, url)
        path = settings.STORAGE_PRIVATE_ROOT / batch.path
        modified = change_xlsx_sheet(
            BytesIO(path.read_bytes()),
            lambda sheet: sheet.find(f"{SPREADSHEET_NS}dimension").set("ref", "A1:XFD3"),
        )
        path.write_bytes(modified.getvalue())
        self.assertContains(self.client.get(url), "Лист Excel превышает допустимые размеры")
        self.assertRedirects(self.generate(batch), reverse("import_mapping", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportStatus.FAILED)
        self.assertIn("Лист Excel превышает допустимые размеры", batch.summary["error"])
        self.assertFalse(batch.rows.exists())

    def test_stale_mapping_revision_cannot_replace_current_mapping(self):
        batch, url = self.upload()
        self.map_batch(batch, url)
        stale = batch.summary["mapping_key"]
        self.map_batch(batch, url)
        self.assertNotEqual(stale, batch.summary["mapping_key"])
        before = self.import_state()
        response = self.client.post(reverse("import_generate_preview", args=[batch.pk]), {"mapping_key": stale}, follow=True)
        self.assertContains(response, "Сопоставление изменилось.")
        self.assertEqual(self.import_state(), before)

    def import_state(self, *, include_batch=True):
        from apps.core.tests.state import PLAN_ROWS, REPORT_ROWS, persisted_state
        from apps.imports.models import ImportRow

        models = (*PLAN_ROWS, *REPORT_ROWS, ImportRow)
        return persisted_state(*models, *([ImportBatch] if include_batch else []), root=settings.STORAGE_PRIVATE_ROOT)

    def test_changed_headers_fail_preview_without_applying_rows(self):
        batch, url = self.upload()
        self.map_batch(batch, url)
        replacement = fixture("xlsx", [self.row], lambda sheet: setattr(sheet["A2"], "value", "Новый код"))
        (settings.STORAGE_PRIVATE_ROOT / batch.path).write_bytes(replacement.read())
        before = self.import_state(include_batch=False)
        self.assertEqual(self.generate(batch).status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportStatus.FAILED)
        self.assertIn("Заголовки изменились.", batch.summary["error"])
        self.assertEqual(self.import_state(include_batch=False), before)

    def test_missing_plan_or_period_at_preview_and_commit(self):
        for stage in ("preview", "commit"):
            for missing in ("plan", "period"):
                with self.subTest(stage=stage, missing=missing):
                    self.client.force_login(make_user(role=Role.DSK))
                    self.direction = make_direction()
                    self.period = make_period(year=2030 + ImportBatch.objects.count())
                    batch, url = self.upload()
                    if stage == "commit":
                        target = self.preview(batch, url)
                    else:
                        self.map_batch(batch, url)
                    if missing == "plan":
                        plan = self.direction.strategic_plan
                        self.direction.delete()
                        plan.delete()
                    else:
                        self.period.delete()
                    before = self.import_state(include_batch=stage == "commit")
                    if stage == "commit":
                        response = self.client.post(target, {"preview_key": batch.summary["preview_key"]})
                        self.assertContains(response, "Данные изменились после предпросмотра. Сформируйте предпросмотр заново.")
                    else:
                        self.assertEqual(self.generate(batch).status_code, 302)
                        batch.refresh_from_db()
                        self.assertEqual(batch.status, ImportStatus.FAILED)
                        self.assertIn("План или отчётный период больше недоступен.", batch.summary["error"])
                    self.assertEqual(self.import_state(include_batch=stage == "commit"), before)

    def test_second_row_failure_rolls_back_first_row_and_commit_callbacks(self):
        batch, url = self.upload(rows=[self.row, ["ROLLBACK", *self.row[1:]]])
        target = self.preview(batch, url)
        before = self.import_state()
        apply = ImportCommitter._apply

        def fail_second(committer, values, period, apply_statuses):
            if values["code"] == "ROLLBACK":
                self.assertTrue(Event.objects.filter(code=self.row[0]).exists())
                self.assertTrue(EventReport.objects.filter(event__code=self.row[0]).exists())
                raise ValidationError("Ошибка после первой строки.")
            return apply(committer, values, period, apply_statuses)

        with patch.object(ImportCommitter, "_apply", fail_second), self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.post(target, {"preview_key": batch.summary["preview_key"], "apply_statuses": "on"})
        self.assertContains(response, "Ошибка после первой строки.")
        self.assertEqual(callbacks, [])
        self.assertEqual(self.import_state(), before)

    def test_real_import_trims_values_and_does_not_evaluate_uncached_formula(self):
        row = ["  TRIM  ", "  Название с пробелами  ", *self.row[2:7], "=1+2", "", "  Комментарий  "]
        batch, url = self.upload(rows=[row])
        self.preview(batch, url)
        parsed = batch.rows.get().parsed
        self.assertEqual((parsed["code"], parsed["title"], parsed["comment"], parsed["actual"]),
                         ("TRIM", "Название с пробелами", "Комментарий", None))
        self.assertFalse(EventReport.objects.exists())

    def test_disallowed_extension_and_expanded_package_leave_no_batch_or_file(self):
        from zipfile import ZIP_DEFLATED

        original = fixture("xlsx", [self.row]).read()
        expanded = BytesIO()
        with ZipFile(BytesIO(original)) as source, ZipFile(expanded, "w", compression=ZIP_DEFLATED) as output:
            for name in source.namelist():
                output.writestr(name, source.read(name))
            with output.open("xl/padding.bin", "w") as part:
                block = bytes(1024**2)
                for _ in range(65):
                    part.write(block)
        for name, content, error in (
            ("valid.xls", original, "расширением не разрешены"),
            ("expanded.xlsx", expanded.getvalue(), "распакован"),
        ):
            with self.subTest(name=name):
                before = self.import_state()
                response = self.client.post(reverse("imports"), {"file": SimpleUploadedFile(name, content, content_type=MIME["xlsx"])})
                self.assertContains(response, error)
                self.assertEqual(self.import_state(), before)

    @override_settings(JOBS_EAGER=False)
    def test_large_import_queues_preview_and_commit_with_owner_only_waiting_page(self):
        from apps.core.jobs import Job, run_job
        from apps.core.enums import JobStatus

        batch, url = self.upload(rows=[self.row, *([["Повтор", *self.row[1:]]] * 200)])
        self.map_batch(batch, url)
        self.assertTrue(batch.summary["queue_preview"])
        waiting = reverse("import_wait", args=[batch.pk])
        preview = reverse("import_preview", args=[batch.pk])

        self.assertRedirects(self.generate(batch), waiting, fetch_redirect_response=False)
        self.assertRedirects(self.generate(batch), waiting, fetch_redirect_response=False)
        batch.refresh_from_db()
        preview_job = Job.objects.get(name="build_import_preview", status=JobStatus.QUEUED)
        self.assertEqual(batch.summary["work_job"], preview_job.pk)
        self.assertFalse(batch.rows.exists())
        self.assertContains(self.client.get(waiting), "В очереди")
        outsider = Client()
        outsider.force_login(make_user(role=Role.DSK))
        self.assertEqual(outsider.get(waiting).status_code, 404)

        run_job(preview_job.pk)
        self.assertRedirects(self.client.get(waiting), preview)
        batch.refresh_from_db()
        self.assertEqual((batch.status, batch.rows.count()), (ImportStatus.PREVIEWED, 201))
        self.assertFalse(Event.objects.exists())
        response = self.client.post(preview, {"preview_key": batch.summary["preview_key"], "apply_statuses": "on"})
        self.assertRedirects(response, waiting, fetch_redirect_response=False)
        commit_job = Job.objects.get(name="commit_import", status=JobStatus.QUEUED)
        self.assertFalse(Event.objects.exists())
        run_job(commit_job.pk)
        self.assertRedirects(self.client.get(waiting), preview)
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportStatus.COMMITTED)
        self.assertEqual(Event.objects.get().code, self.row[0])
        self.assertEqual(EventReport.objects.get().execution_status, ExecutionStatus.PARTIAL)

    @override_settings(JOBS_EAGER=False)
    def test_queued_preview_checks_mapping_revision_and_active_role(self):
        from apps.core.enums import JobStatus
        from apps.core.jobs import Job, run_job
        from apps.imports.services import save_mapping

        batch, url = self.upload(rows=[self.row] * 201)
        self.map_batch(batch, url)
        waiting = reverse("import_wait", args=[batch.pk])
        self.assertRedirects(self.generate(batch), waiting, fetch_redirect_response=False)
        obsolete = Job.objects.get(name="build_import_preview")
        save_mapping(self.dsk, batch, batch.headers, batch.summary["table"],
                     {"plan": self.direction.strategic_plan, "period": self.period,
                      "mapping_key": batch.summary["mapping_key"]}, batch.mapping, queue_preview=True)
        run_job(obsolete.pk)
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportStatus.MAPPED)
        self.assertFalse(batch.rows.exists())

        self.assertRedirects(self.generate(batch), waiting, fetch_redirect_response=False)
        job = Job.objects.get(name="build_import_preview", status=JobStatus.QUEUED)
        self.dsk.role = Role.LEADERSHIP
        self.dsk.save(update_fields=["role"])
        run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, JobStatus.FAILED)
        self.assertFalse(batch.rows.exists())
        self.dsk.role = Role.DSK
        self.dsk.save(update_fields=["role"])
        self.assertContains(self.client.get(waiting), "Доступ к импорту отозван.")
