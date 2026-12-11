import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from zipfile import ZipFile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from docx import Document
from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries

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


HEADER_SCAN_ROWS = 5000
SPREADSHEET_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
FORMAT_LITERAL = re.compile(r'"[^"]*"|\\.|_.|\*.')


@dataclass(frozen=True)
class PercentageCell:
    value: str


def read_table(rows):
    return _read_table((cells, None) for cells in rows)


def _read_table(rows, *, headers_only=False, stop_after=None):
    limit = settings.STRATMONITOR["import_max_rows"]
    headers, data = [], []
    for number, (cells, filled) in enumerate(rows, 1):
        if not headers and number > HEADER_SCAN_ROWS:
            break
        values = [cell if isinstance(cell, PercentageCell) else cell_text(cell) for cell in cells]
        if not headers:
            if (filled if filled is not None else sum(map(bool, values))) >= 3:
                if filled is None:
                    while not values[-1]:
                        values.pop()
                headers = [value.value if isinstance(value, PercentageCell) else value for value in values]
                if headers_only:
                    break
            continue
        if any(values):
            if len(data) == limit:
                raise ValidationError(_("Таблица должна содержать не более %(limit)s строк данных.") % {"limit": limit})
            data.append((number, values[:len(headers)]))
            if stop_after is not None and len(data) >= stop_after:
                break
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
    def table(book, index, *, headers_only=False, stop_after=None):
        sheet = book.worksheets[index]
        # Read-only openpyxl preserves number formats but does not expose merged ranges.
        xml = read_xml(book._archive, sheet._worksheet_path, MAX_XML_BYTES)
        height, width, starts = SpreadsheetTableReader._check_layout(xml)
        rows = sheet.iter_rows(max_row=height, max_col=width) if height and width else ()
        return _read_table(((cells, None) for cells in SpreadsheetTableReader._rows(rows, starts)),
                           headers_only=headers_only, stop_after=stop_after)

    @staticmethod
    def _check_layout(xml):
        limits = settings.STRATMONITOR
        max_rows = HEADER_SCAN_ROWS + limits["import_max_rows"]
        max_columns = limits["import_max_columns"]
        max_span = limits["import_max_cell_span"]
        max_cells = limits["import_max_logical_cells"]
        error = _("Лист Excel превышает допустимые размеры или содержит некорректное объединение ячеек.")
        height = width = 0

        def include(row, column):
            nonlocal height, width
            height, width = max(height, row), max(width, column)
            if row < 1 or column < 1 or height > max_rows or width > max_columns or height * width > max_cells:
                raise ValidationError(error)

        starts = {}
        try:
            for dimension in xml.iter(f"{SPREADSHEET_NS}dimension"):
                left, top, right, bottom = range_boundaries(dimension.attrib["ref"])
                if not (1 <= left <= right and 1 <= top <= bottom):
                    raise ValidationError(error)
                include(bottom, right)

            previous_row = 0
            for row in xml.iter(f"{SPREADSHEET_NS}row"):
                number = int(row.get("r", previous_row + 1))
                if number <= previous_row:
                    raise ValidationError(error)
                include(number, 1)
                previous_row, previous_column = number, 0
                for cell in row:
                    reference = cell.get("r")
                    cell_row, column = coordinate_to_tuple(reference) if reference else (number, previous_column + 1)
                    if cell_row != number or column <= previous_column:
                        raise ValidationError(error)
                    include(cell_row, column)
                    previous_column = column

            merged_cells = 0
            for merge in xml.iter(f"{SPREADSHEET_NS}mergeCell"):
                left, top, right, bottom = range_boundaries(merge.attrib["ref"])
                rows, columns = bottom - top + 1, right - left + 1
                merged_cells += rows * columns
                if min(left, top, rows, columns) < 1 or max(rows, columns) > max_span or merged_cells > max_cells:
                    raise ValidationError(error)
                include(bottom, right)
                if top < bottom:
                    starts.setdefault(top, []).append((left - 1, bottom))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError(error) from exc
        return height, width, starts

    @staticmethod
    def _rows(rows, starts):
        active = {}
        for number, cells in enumerate(rows, 1):
            values = []
            for cell in cells:
                value = cell.value
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    sections = FORMAT_LITERAL.sub("", cell.number_format).split(";")
                    section = 1 if value < 0 and len(sections) > 1 else 2 if value == 0 and len(sections) > 2 else 0
                    if "%" in sections[section]:
                        value = PercentageCell(cell_text(value))
                values.append(value)
            for column, (end, value) in list(active.items()):
                if number > end:
                    del active[column]
                elif value is not None:
                    values.extend([None] * max(0, column + 1 - len(values)))
                    values[column] = value
            for column, end in starts.get(number, ()):
                if column < len(values):
                    active[column] = end, values[column]
            yield values


class WordTableReader:
    @staticmethod
    def open(source):
        return Document(source)

    @staticmethod
    def choices(document):
        return [(index, _("Таблица %(number)s") % {"number": index + 1})
                for index in range(len(document.tables))]

    @staticmethod
    def table(document, index, *, headers_only=False, stop_after=None):
        table = document.tables[index]
        WordTableReader._check_layout(table)
        texts = {}
        width = len(table.columns)

        def text(cell):
            # Merged positions share an XML cell. Extract and trim its text only once.
            if cell._tc not in texts:
                texts[cell._tc] = cell_text(cell.text)
            return texts[cell._tc]

        def rows():
            for row in table.rows:
                cells = row.cells
                values = [""] * row.grid_cols_before + [text(cell) for cell in cells] + [""] * row.grid_cols_after
                values.extend([""] * max(0, width - len(values)))
                filled = len({cell._tc for cell in cells if text(cell)})
                yield values, filled

        return _read_table(rows(), headers_only=headers_only, stop_after=stop_after)

    @staticmethod
    def _check_layout(table):
        limits = settings.STRATMONITOR
        max_columns = limits["import_max_columns"]
        max_span = limits["import_max_cell_span"]
        max_cells = limits["import_max_logical_cells"]
        error = _("Таблица Word превышает допустимые размеры или содержит некорректное объединение ячеек.")
        if len(table.columns) > max_columns:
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
