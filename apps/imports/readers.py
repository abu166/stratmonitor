from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from zipfile import ZipFile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from docx import Document
from openpyxl import load_workbook

from apps.core.enums import ImportSource
from apps.reports.files import MAX_XML_BYTES, read_xml


def cell_text(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    return str(value).strip()


@dataclass(frozen=True)
class SourceTable:
    headers: list
    rows: list


def read_table(rows):
    limit = settings.STRATMONITOR["import_max_rows"]
    headers, data = [], []
    for number, cells in enumerate(rows, 1):
        if not headers and number > limit:
            break
        values = [cell_text(cell) for cell in cells]
        if not headers:
            if sum(bool(value) for value in values) >= 3:
                while not values[-1]:
                    values.pop()
                headers, header_row = values, number
            continue
        if number - header_row > limit:
            raise ValidationError(_("Таблица должна содержать не более %(limit)s строк данных.") % {"limit": limit})
        if any(values):
            data.append((number, values[:len(headers)]))
    if not headers:
        raise ValidationError(_("В таблице не найден заголовок с тремя заполненными столбцами."))
    return SourceTable(headers, data)


class SpreadsheetTableReader:
    @staticmethod
    def open(source):
        return load_workbook(source, read_only=True, data_only=True, keep_links=False)

    @staticmethod
    def choices(book):
        return list(enumerate(book.sheetnames))

    @staticmethod
    def table(book, index):
        sheet = book.worksheets[index]
        sheet.reset_dimensions()
        return read_table(sheet.iter_rows(values_only=True))


class WordTableReader:
    @staticmethod
    def open(source):
        return Document(source)

    @staticmethod
    def choices(document):
        return [(index, _("Таблица %(number)s") % {"number": index + 1})
                for index in range(len(document.tables))]

    @staticmethod
    def table(document, index):
        table = document.tables[index]
        WordTableReader._check_layout(table)
        texts = {}

        def text(cell):
            # Merged positions share an XML cell. Extract and trim its text only once.
            if cell._tc not in texts:
                texts[cell._tc] = cell_text(cell.text)
            return texts[cell._tc]

        return read_table((text(cell) for cell in row.cells) for row in table.rows)

    @staticmethod
    def _check_layout(table):
        limits = settings.STRATMONITOR
        max_columns = limits["import_max_columns"]
        max_span = limits["import_max_cell_span"]
        max_cells = limits["import_max_logical_cells"]
        error = _("Таблица Word превышает допустимые размеры или содержит некорректное объединение ячеек.")
        if len(table.columns) > max_columns or len(table.rows) > 2 * limits["import_max_rows"]:
            raise ValidationError(error)

        total = 0
        previous_merges = {}
        for row in table.rows:
            # Inspect the XML before row.cells expands horizontal and vertical merges.
            column, trailing = row.grid_cols_before, row.grid_cols_after
            if min(column, trailing) < 0 or column + trailing > max_columns:
                raise ValidationError(error)
            merges = {}
            for cell in row._tr.tc_lst:
                span = cell.grid_span
                if not 1 <= span <= max_span or column + span + trailing > max_columns:
                    raise ValidationError(error)
                key = (column, span)
                if cell.vMerge == "continue":
                    length = previous_merges.get(key)
                    if length is None or length >= max_span:
                        raise ValidationError(error)
                    merges[key] = length + 1
                elif cell.vMerge == "restart":
                    merges[key] = 1
                column += span
            total += column + trailing
            if total > max_cells:
                raise ValidationError(error)
            previous_merges = merges


@contextmanager
def open_reader(source, source_type):
    reader = SpreadsheetTableReader if source_type == ImportSource.XLSX else WordTableReader
    loaded = None
    try:
        with ZipFile(source) as package:
            expanded = sum(part.file_size for part in package.infolist())
            if expanded > 64 * 1024**2:
                raise ValidationError(_("Содержимое распакованного документа превышает 64 МБ."))
            for part in package.namelist():
                if part.lower().endswith((".xml", ".rels")):
                    read_xml(package, part, MAX_XML_BYTES)
        source.seek(0)
        loaded = reader.open(source)
        yield reader, loaded
    except ValidationError:
        raise
    except Exception as error:
        raise ValidationError(_("Не удалось прочитать таблицы в документе.")) from error
    finally:
        if source_type == ImportSource.XLSX and loaded is not None:
            loaded.close()


@contextmanager
def batch_reader(batch):
    root = settings.STORAGE_PRIVATE_ROOT.resolve()
    path = (root / batch.path).resolve()
    if path.parent != root / "imports" / str(batch.user_id):
        raise ValidationError(_("Исходный файл недоступен."))
    try:
        with path.open("rb") as source, open_reader(source, batch.source_type) as result:
            yield result
    except OSError as error:
        raise ValidationError(_("Исходный файл недоступен.")) from error
