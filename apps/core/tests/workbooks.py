from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook

from apps.reports.files import MIME


def workbook_upload(book, name="Реестр.xlsx"):
    data = BytesIO()
    book.save(data)
    return SimpleUploadedFile(name, data.getvalue(), content_type=MIME["xlsx"])


def workbook_rows(rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    return book
