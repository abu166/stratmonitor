from copy import copy
from decimal import Decimal

from django.utils.functional import Promise
from django.utils.translation import gettext as _
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, NamedStyle, PatternFill
from openpyxl.utils import get_column_letter

from apps.core.office_text import excel_text
from apps.core.private_files import open_private
from apps.analytics.metrics import DEPARTMENT_HEADERS, STATUS_LABELS
from apps.reports.deadlines import DeadlineResolver
from apps.reports.exchange import COLUMNS, SHEET_NAME

from .data import date_label

EXCEL_SIGNIFICANT_DIGITS = 15


class SafeCell:
    @staticmethod
    def set(cell, value, *, exchange=False):
        if exchange:
            cell._style = copy(cell._style)
            cell.quotePrefix = False
        if isinstance(value, Decimal):
            digits = value.as_tuple().digits
            significant = len(digits)
            while significant > EXCEL_SIGNIFICANT_DIGITS and digits[significant - 1] == 0:
                significant -= 1
            if significant > EXCEL_SIGNIFICANT_DIGITS:
                value = format(value, "f")
        if (isinstance(value, int) and abs(value) >= 10**EXCEL_SIGNIFICANT_DIGITS
                and len(str(abs(value)).rstrip("0")) > EXCEL_SIGNIFICANT_DIGITS):
            value = str(value)
        if not isinstance(value, (str, Promise)):
            cell.value = value
            return
        cleaned, escaped = excel_text(str(value))
        if escaped:
            cleaned = "'" + cleaned
            if exchange:
                cell.quotePrefix = True
        cell.value = cleaned
        cell.data_type = "s"


BODY_STYLE = "Table body"
HEADER_STYLE = "Table header"


class ExcelReportBuilder:
    @staticmethod
    def _cells(sheet, count, style):
        cells = [WriteOnlyCell(sheet) for _ in range(count)]
        for cell in cells:
            cell.style = style
        return cells

    @staticmethod
    def _row(sheet, cells, values, *, exchange=False):
        for cell, value in zip(cells, values, strict=True):
            SafeCell.set(cell, value, exchange=exchange)
        sheet.append(cells)

    def _table(self, sheet, headers, rows, widths, *, first_row=1, exchange=False):
        if first_row == 1:
            self._layout(sheet, widths, first_row=first_row)
        self._row(sheet, self._cells(sheet, len(headers), HEADER_STYLE), headers)
        cells = self._cells(sheet, len(headers), BODY_STYLE)
        last_row = first_row
        for last_row, values in enumerate(rows, first_row + 1):
            self._row(sheet, cells, values, exchange=exchange)
        sheet.auto_filter.ref = f"A{first_row}:{get_column_letter(len(headers))}{last_row}"

    @staticmethod
    def _layout(sheet, widths, *, first_row):
        sheet.freeze_panes = f"A{first_row + 1}"
        for number, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(number)].width = width

    def build(self, data, destination, *, evidence_paths=None):
        total, directions, departments = data.summaries()
        book = Workbook(write_only=True)
        alignment = Alignment(vertical="top", wrap_text=True)
        book.add_named_style(NamedStyle(name=BODY_STYLE, alignment=alignment))
        book.add_named_style(NamedStyle(
            name=HEADER_STYLE, alignment=alignment, font=Font(bold=True, color="FFFFFF"),
            fill=PatternFill("solid", fgColor="1F3864"),
        ))
        summary = book.create_sheet(_("Сводка"))
        widths = [44, 24, 18, 25, 16, 18, 18, 16]
        kpis = total.kpis()
        first_row = len(kpis) + 3
        self._layout(summary, widths, first_row=first_row)
        self._row(summary, self._cells(summary, 2, HEADER_STYLE), [_("Диапазон"), data.date_range])
        cells = self._cells(summary, 2, BODY_STYLE)
        for label, value, _is_percent in kpis:
            self._row(summary, cells, [label, value])
        summary.append([None])
        self._table(summary, [_("Направление"), _("Мероприятий"), *STATUS_LABELS.values(), _("Индекс, %")],
                    ([str(direction), stats.assigned, *stats.execution.counts.values(), stats.execution.index]
                     for direction, stats in directions), widths, first_row=first_row)
        self._table(book.create_sheet(_("Мероприятия")), [
            _("Код"), _("Направление"), _("Название"), _("Исполнители"), _("Цель"), _("Факт"),
            _("Прогресс, %"), _("Срок"), _("Дата отправки"), _("В срок"), _("Статус"), _("Комментарий ДСК"),
            _("Файлов"), _("Отчётный период"), _("Единица измерения"), _("Задержка, дн."),
        ], data.event_rows(), [14, 30, 48, 36, 14, 14, 16, 15, 18, 12, 25, 42, 12, 25, 20, 16])
        self._table(book.create_sheet(_("Департаменты")), DEPARTMENT_HEADERS,
                    ([department.short_name, *stats.table_values()] for department, stats in departments),
                    [28, 14, 15, 24, 14, 16, 15, 14, 14, 25, 15])
        evidence_headers = [_("Код"), _("Имя файла"), _("Версия"), _("Загрузил"), _("Дата загрузки"), "SHA-256"]
        widths = [15, 45, 12, 35, 18, 67]
        if evidence_paths is not None:
            evidence_headers.append(_("Путь в ZIP"))
            widths.append(64)
        self._table(book.create_sheet(_("Доказательства")), evidence_headers, (
            [file.event_report.event.code, file.original_name, file.version, file.uploaded_by.get_full_name(),
             date_label(DeadlineResolver.local_date(file.created_at)), file.sha256]
            + ([evidence_paths[file.pk]] if evidence_paths is not None else [])
            for file in data.evidence()
        ), widths)
        self._table(book.create_sheet(SHEET_NAME), COLUMNS.values(), data.exchange_rows(),
                    [14, 16, 18, 18, 30, 22, 22, 22, 20, 22, 45, 45, 26], exchange=True)
        with open_private(destination, "wb") as output:
            book.save(output)
