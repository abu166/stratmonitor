from collections import Counter
from pathlib import Path
from re import sub
from tempfile import TemporaryDirectory
from unicodedata import normalize
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import Http404
from django.utils.translation import gettext as _

from apps.core.private_files import ensure_directory, open_private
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

    @staticmethod
    def evidence_entries(data):
        folders = {}
        evidence = list(data.evidence())
        for result, _attachment in evidence:
            event = result.event
            direction = event.direction
            folders[event.pk] = (zip_component(f"{direction.number}. {direction.title}"), zip_component(event.code))
        counts = Counter((folder.casefold(), code.casefold()) for folder, code in folders.values())
        paths, used = {}, set()
        for result, attachment in evidence:
            event = result.event
            folder, code = folders[event.pk]
            if counts[folder.casefold(), code.casefold()] > 1:
                suffix = f"~{event.pk}"
                code = zip_component(event.code, limit=100 - len(suffix)) + suffix
            name = zip_component(f"{attachment.version}_{attachment.original_name}", limit=150)
            entry = f"{folder}/{code}/{name}"
            if entry.casefold() in used:
                name = zip_component(f"{attachment.version}_{attachment.original_name}", limit=125)
                entry = f"{folder}/{code}/~{attachment.pk}_{name}"
            used.add(entry.casefold())
            paths[attachment.pk] = entry
        return evidence, paths

    def build(self, data, destination):
        evidence, paths = self.evidence_entries(data)
        with TemporaryDirectory(dir=destination.parent) as temporary:
            ensure_directory(Path(temporary))
            spreadsheet = Path(temporary) / "report.xlsx"
            ExcelReportBuilder().build(data, spreadsheet, evidence_paths=paths)
            total = spreadsheet.stat().st_size
            self._check_size(total)
            zip_path = Path(temporary) / "evidence.zip"
            with open_private(zip_path) as output, ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
                archive.write(spreadsheet, "report.xlsx")
                for _result, attachment in evidence:
                    self._check_size(total + attachment.size)
                    try:
                        with (AttachmentStorage.open(attachment) as source,
                              archive.open(paths[attachment.pk], "w", force_zip64=True) as target):
                            while chunk := source.read(1024 * 1024):
                                total += len(chunk)
                                self._check_size(total)
                                target.write(chunk)
                    except Http404 as error:
                        raise ValidationError(_("Подтверждающий документ недоступен.")) from error
            self._check_size(zip_path.stat().st_size)
            zip_path.replace(destination)
