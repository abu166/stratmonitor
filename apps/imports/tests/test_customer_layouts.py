from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904, to_excel

from apps.core.enums import ImportAction, Role, TargetType
from apps.core.tests.factories import make_department, make_direction, make_period, make_user
from apps.imports.models import ImportBatch
from apps.plan.models import Event
from apps.reports.files import MIME


def upload(book, name="Реестр.xlsx"):
    data = BytesIO()
    book.save(data)
    return SimpleUploadedFile(name, data.getvalue(), content_type=MIME["xlsx"])


class CustomerLayoutTests(TestCase):
    def setUp(self):
        self.enterContext(self.settings(STORAGE_PRIVATE_ROOT=Path(self.enterContext(TemporaryDirectory()))))
        self.client.force_login(make_user(role=Role.DSK))
        self.direction = make_direction()
        self.period = make_period()
        make_department(short_name="Наука")

    def test_merged_headers_selected_row_1904_serial_formats_binary_scaled_amount_and_unit_conflict(self):
        book = Workbook()
        book.epoch = CALENDAR_MAC_1904
        sheet = book.active
        sheet.append(["Лишний", "заголовок", "с тремя ячейками"])
        sheet.append(["№ п/п", "Наименование мероприятия", "Ответственный", "Показатели", None,
                      "Срок исполнения", "Отметка об исполнении", "Примечание", "Единица измерения"])
        sheet.append([None, None, None, "Ожидаемый результат", "Факт"])
        sheet.merge_cells("D2:E2")
        for column in "ABCFGHI":
            sheet.merge_cells(f"{column}2:{column}3")
        serial = to_excel(date(2026, 9, 30), epoch=book.epoch)
        sheet.append(["1.2.3", "Доля", "Наука", 0.45, 0.35, serial, "Не оценено", "Комментарий"])
        sheet.append(["1.2.4", "Выполнение", "Наука", "−", "+", serial, "Исполнено", "Комментарий"])
        sheet.append(["1.2.5", "Сумма", "Наука", "500 млн тг", "320 млн тг", serial, "В работе", "Комментарий"])
        sheet.append(["1.2.6", "Ошибка единицы", "Наука", 0.45, 0.35, serial, None, None, "чел."])
        for coordinate in ("D4", "E4", "D7", "E7"):
            sheet[coordinate].number_format = "0%"
        response = self.client.post(reverse("imports"), {"file": upload(book)})
        self.assertEqual(response.status_code, 302)
        batch = ImportBatch.objects.get()
        url = f"{response.url}?table=0&header_row=2"
        mapping = self.client.get(url).context["form"].initial
        self.assertEqual(mapping, {"code": 0, "title": 1, "executors": 2, "target": 3, "actual": 4,
                                   "deadline": 5, "status": 6, "comment": 7, "unit": 8})
        self.assertEqual(self.client.post(url, mapping | {
            "plan": self.direction.strategic_plan_id, "period": self.period.pk,
        }).status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.summary["header_row"], 2)
        response = self.client.post(reverse("import_generate_preview", args=[batch.pk]), {
            "mapping_key": batch.summary["mapping_key"],
        })
        batch.refresh_from_db()
        rows = list(batch.rows.all())
        self.assertEqual([row.row_number for row in rows], [4, 5, 6, 7])
        self.assertEqual([row.action for row in rows], [ImportAction.CREATE] * 3 + [ImportAction.SKIP])
        self.assertIn("Единица измерения не соответствует", rows[-1].errors[0])
        self.assertEqual(self.client.post(response.url, {"preview_key": batch.summary["preview_key"]}).status_code, 302)
        events = list(Event.objects.order_by("code"))
        self.assertEqual([(event.target_type, event.target_value, event.unit) for event in events], [
            (TargetType.PERCENT, 45, "%"), (TargetType.BINARY, None, None), (TargetType.AMOUNT, 500_000_000, "тг"),
        ])
        self.assertEqual(events[0].reports.get().actual_value, 35)
        self.assertEqual(events[0].reports.get().executor_comment, "Комментарий")
        self.assertTrue(events[1].reports.get().actual_binary)
        self.assertEqual(events[2].reports.get().actual_value, 320_000_000)
        self.assertTrue(all(event.deadline == date(2026, 9, 30) for event in events))

    def test_plain_serial_number_is_not_automapped(self):
        book = Workbook()
        book.active.append(["№", "Наименование мероприятия", "Ответственный"])
        book.active.append([1, "Мероприятие", "Наука"])
        response = self.client.post(reverse("imports"), {"file": upload(book)})
        self.assertNotIn("code", self.client.get(f"{response.url}?table=0").context["form"].initial)

    def test_reference_application_form_is_rejected_before_mapping(self):
        book = Workbook()
        book.active.title = "1. Общие сведения"
        book.create_sheet("3. Декомпозиция процесса")
        book.create_sheet("4. Требования к модулю")
        response = self.client.post(reverse("imports"), {"file": upload(book)})
        self.assertContains(response, "Этот файл — форма заявки, а не реестр мероприятий")
        self.assertFalse(ImportBatch.objects.exists())
