import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from itertools import chain
from zipfile import ZipFile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from docx import Document
from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries
from openpyxl.utils.datetime import from_excel

from apps.core.enums import ImportSource
from apps.core.office_text import FORMULA_PREFIXES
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
    header_row: int = 1


HEADER_SCAN_ROWS = 5000
SPREADSHEET_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
FORMAT_LITERAL = re.compile(r'"[^"]*"|\\.|_.|\*.')


@dataclass(frozen=True)
class PercentageCell:
    value: str


@dataclass(frozen=True)
class GeneralNumber:
    value: str
    date: str


def read_table(rows):
    return _read_table((cells, None) for cells in rows)


def _read_table(rows, *, headers_only=False, stop_after=None, header_row=None, merges=None, exchange=False):
    limit = settings.STRATMONITOR["import_max_rows"]
    headers, data = [], []
    numbered = enumerate(rows, 1)
    while candidate := next(numbered, None):
        number, (cells, filled) = candidate
        if number > HEADER_SCAN_ROWS:
            break
        if header_row and number != header_row:
            continue
        values = [cell if exchange and isinstance(cell, str) else header_text(cell) for cell in cells]
        count = filled if filled is not None else sum(map(bool, values))
        selected = merges.get(number, ()) if merges and not exchange else ()
        if selected and (header_row or count >= 2):
            second = next(numbered, None)
            if second:
                combined = combined_header(values, [header_text(cell) for cell in second[1][0]], selected, number)
                if combined and sum(map(bool, combined)) >= 3:
                    values = combined
                    count = sum(map(bool, combined))
                else:
                    numbered = chain((second,), numbered)
        if not header_row and count < 3:
            continue
        first_row = number
        headers = values
        while filled is None and headers and not headers[-1]:
            headers.pop()
        if any(headers):
            break
    if not any(headers):
        if exchange and headers_only:
            return SourceTable([], [])
        raise ValidationError(_("В таблице не найден заголовок с тремя заполненными столбцами."))
    if not headers_only:
        for number, (cells, _filled) in numbered:
            values = [
                cell if isinstance(cell, (PercentageCell, GeneralNumber)) else
                cell if exchange and isinstance(cell, str) else cell_text(cell)
                for cell in cells
            ]
            if any(values):
                if len(data) == limit:
                    raise ValidationError(_("Таблица должна содержать не более %(limit)s строк данных.") % {"limit": limit})
                data.append((number, values[:len(headers)]))
                if stop_after is not None and len(data) >= stop_after:
                    break
    return SourceTable(headers, data, first_row)


def header_text(cell):
    return cell.value if isinstance(cell, (PercentageCell, GeneralNumber)) else cell_text(cell)


def combined_header(upper, lower, merges, number):
    groups = [(left, right) for left, right, bottom in merges if left < right and bottom == number]
    if not any(any(lower[left:right + 1]) for left, right in groups) and not any(
        bottom == number + 1 for _, _, bottom in merges
    ):
        return None
    for left, right in groups:
        upper[left:right + 1] = [upper[left]] * (right - left + 1)
    return [" / ".join(dict.fromkeys(filter(None, (top, bottom))))
            for top, bottom in zip(upper, lower, strict=True)]


class SpreadsheetTableReader:
    @staticmethod
    def open(source):
        return load_workbook(source, read_only=True, data_only=True, keep_links=False)

    @staticmethod
    def choices(book):
        return list(enumerate(book.sheetnames))

    @staticmethod
    def table(book, index, *, headers_only=False, stop_after=None, header_row=None, exchange=False):
        sheet = book.worksheets[index]
        # Read-only openpyxl preserves number formats but does not expose merged ranges.
        xml = read_xml(book._archive, sheet._worksheet_path, MAX_XML_BYTES)
        height, width, merges = SpreadsheetTableReader._check_layout(xml)
        rows = sheet.iter_rows(max_row=height, max_col=width) if height and width else ()
        return _read_table(((cells, None) for cells in SpreadsheetTableReader._rows(rows, merges, book.epoch, exchange=exchange)),
                           headers_only=headers_only, stop_after=stop_after, header_row=header_row,
                           merges=merges, exchange=exchange)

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
                starts.setdefault(top, []).append((left - 1, right - 1, bottom))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError(error) from exc
        return height, width, starts

    @staticmethod
    def _rows(rows, starts, epoch, *, exchange):
        active = {}
        for number, cells in enumerate(rows, 1):
            values = []
            for cell in cells:
                value = cell.value
                if (exchange and isinstance(value, str) and len(value) >= 2 and value[0] == "'"
                        and value[1] in FORMULA_PREFIXES and cell.style_array.quotePrefix):
                    value = value[1:]
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    sections = FORMAT_LITERAL.sub("", cell.number_format).split(";")
                    section = 1 if value < 0 and len(sections) > 1 else 2 if value == 0 and len(sections) > 2 else 0
                    if "%" in sections[section]:
                        value = PercentageCell(cell_text(value))
                    elif cell.number_format == "General" and 0 < value <= 75000:
                        converted = from_excel(value, epoch)
                        if isinstance(converted, datetime) and 1990 <= converted.year <= 2100:
                            value = GeneralNumber(cell_text(value), cell_text(converted))
                values.append(value)
            for column, (end, value) in list(active.items()):
                if number > end:
                    del active[column]
                elif value is not None:
                    values.extend([None] * max(0, column + 1 - len(values)))
                    values[column] = value
            for column, _right, end in starts.get(number, ()):
                if number < end:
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
    def table(document, index, *, headers_only=False, stop_after=None, header_row=None):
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

        return _read_table(rows(), headers_only=headers_only, stop_after=stop_after, header_row=header_row)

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
