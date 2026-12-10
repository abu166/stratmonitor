import re
from decimal import Decimal

from django.utils.functional import Promise
from django.utils.translation import gettext as _
from openpyxl import Workbook
from openpyxl.cell import Cell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from apps.core.private_files import open_private
from apps.analytics.metrics import DEPARTMENT_HEADERS, STATUS_LABELS
from apps.core.decimals import PORTABLE_DECIMAL_DIGITS
from apps.reports.deadlines import DeadlineResolver

from .data import date_label

INVALID_XML = re.compile(r"[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")


class SafeCell:
    @staticmethod
    def set(cell, value):
        if isinstance(value, Decimal) and len("".join(map(str, value.as_tuple().digits)).rstrip("0")) > PORTABLE_DECIMAL_DIGITS:
            value = format(value, "f")
        if isinstance(value, int) and not isinstance(value, bool) and len(str(abs(value)).rstrip("0")) > PORTABLE_DECIMAL_DIGITS:
            value = str(value)
        if not isinstance(value, (str, Promise)):
            cell.value = value
            return
        cleaned = INVALID_XML.sub("", str(value))
        if cleaned.startswith(("=", "+", "-", "@", "\t", "\r")):
            cleaned = "'" + cleaned
        cell.value = cleaned
        cell.data_type = "s"


class ExcelReportBuilder:
    @staticmethod
    def _row(sheet, values, *, header=False):
        cells = []
        for value in values:
            cell = Cell(sheet)
            SafeCell.set(cell, value)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if header:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="1F3864")
            cells.append(cell)
        sheet.append(cells)

    def _table(self, sheet, headers, rows, widths):
        self._row(sheet, headers, header=True)
        first_row = sheet.max_row
        for values in rows:
            self._row(sheet, values)
        sheet.freeze_panes = f"A{first_row + 1}"
        sheet.auto_filter.ref = f"A{first_row}:{get_column_letter(len(headers))}{sheet.max_row}"
        for number, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(number)].width = width

    def build(self, data, destination, *, evidence_paths=None):
        book = Workbook()
        summary = book.active
        summary.title = _("Сводка")
        self._row(summary, [_("Диапазон"), data.date_range], header=True)
        for label, value, _is_percent in data.summary.kpis():
            self._row(summary, [label, value])
        self._row(summary, [None])
        self._table(summary, [_("Направление"), _("Мероприятий"), *STATUS_LABELS.values(), _("Индекс, %")],
                    ([str(direction), stats.assigned, *stats.execution.counts.values(), stats.execution.index]
                     for direction, stats in data.directions), [44, 24, 18, 25, 16, 18, 18, 16])
        self._table(book.create_sheet(_("Мероприятия")), [
            _("Код"), _("Направление"), _("Название"), _("Исполнители"), _("Цель"), _("Факт"),
            _("Прогресс, %"), _("Срок"), _("Дата отправки"), _("В срок"), _("Статус"), _("Комментарий ДСК"),
            _("Файлов"), _("Отчётный период"), _("Единица измерения"), _("Задержка, дн."),
        ], data.event_rows(), [14, 30, 48, 36, 14, 14, 16, 15, 18, 12, 25, 42, 12, 25, 20, 16])
        self._table(book.create_sheet(_("Департаменты")), DEPARTMENT_HEADERS,
                    ([department.short_name, *stats.table_values()] for department, stats in data.departments),
                    [28, 14, 15, 24, 14, 16, 15, 14, 14, 25, 15])
        evidence_headers = [_("Код"), _("Имя файла"), _("Версия"), _("Загрузил"), _("Дата загрузки"), "SHA-256"]
        widths = [15, 45, 12, 35, 18, 67]
        if evidence_paths is not None:
            evidence_headers.append(_("Путь в ZIP"))
            widths.append(64)
        self._table(book.create_sheet(_("Доказательства")), evidence_headers, (
            [result.event.code, file.original_name, file.version, file.uploaded_by.get_full_name(),
             date_label(DeadlineResolver.local_date(file.created_at)), file.sha256]
            + ([evidence_paths[file.pk]] if evidence_paths is not None else [])
            for result, file in data.evidence()
        ), widths)
        with open_private(destination, "wb") as output:
            book.save(output)
