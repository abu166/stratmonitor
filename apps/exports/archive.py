from pathlib import Path
from re import sub
from tempfile import TemporaryDirectory
from unicodedata import normalize
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import Http404
from django.utils.translation import gettext as _

from apps.reports.files import AttachmentStorage

from .excel import ExcelReportBuilder


def zip_component(value, *, limit=100):
    value = normalize("NFKC", str(value))
    value = sub(r'[^\w. ()-]+', "_", value).strip(" .")
    bounded = value.encode("utf-8")[:limit].decode("utf-8", errors="ignore").rstrip(" .")
    return bounded or "_"


class EvidenceZipBuilder:
    @staticmethod
    def _check_size(size):
        if size > settings.STRATMONITOR["zip_max_bytes"]:
            raise ValidationError(_("Выгрузка превысила допустимый размер ZIP (%(mb)s МБ).") % {
                "mb": settings.STRATMONITOR["zip_max_bytes"] / 1024**2,
            })

    def build(self, data, destination):
        with TemporaryDirectory(dir=destination.parent) as temporary:
            spreadsheet = Path(temporary) / "report.xlsx"
            ExcelReportBuilder().build(data, spreadsheet)
            total = spreadsheet.stat().st_size
            self._check_size(total)
            used = set()
            zip_path = Path(temporary) / "evidence.zip"
            with ZipFile(zip_path, "w", compression=ZIP_DEFLATED) as archive:
                archive.write(spreadsheet, "report.xlsx")
                for result, attachment in data.evidence():
                    direction = result.event.direction
                    folder = zip_component(f"{direction.number}. {direction.title}")
                    code = zip_component(result.event.code)
                    name = zip_component(f"{attachment.version}_{attachment.original_name}", limit=150)
                    entry = f"{folder}/{code}/{name}"
                    if entry.casefold() in used:
                        entry = f"{folder}/{code}/{zip_component(f'{attachment.version}_{attachment.pk}_{attachment.original_name}', limit=150)}"
                        while entry.casefold() in used:
                            entry = f"{folder}/{code}/_{entry.rsplit('/', 1)[-1]}"
                    if len(entry.rsplit("/", 1)[-1].encode("utf-8")) > 200:
                        raise ValidationError(_("Не удалось подобрать уникальное имя файла в ZIP."))
                    used.add(entry.casefold())
                    self._check_size(total + attachment.size)
                    try:
                        with AttachmentStorage.open(attachment) as source, archive.open(entry, "w", force_zip64=True) as target:
                            while chunk := source.read(1024 * 1024):
                                total += len(chunk)
                                self._check_size(total)
                                target.write(chunk)
                    except Http404 as error:
                        raise ValidationError(_("Подтверждающий документ недоступен.")) from error
            self._check_size(zip_path.stat().st_size)
            zip_path.replace(destination)
