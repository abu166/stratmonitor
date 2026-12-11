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
from apps.reports.exchange import period_code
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
        if size > settings.EXPORT_ZIP_MAX_BYTES:
            raise ValidationError(_("Выгрузка превысила допустимый размер ZIP (%(mb)s МБ). Сократите диапазон дат или выберите департамент.") % {
                "mb": settings.EXPORT_ZIP_MAX_BYTES / 1024**2,
            })

    def evidence_entries(self, data):
        folders = {
            pk: (zip_component(f"{number}. {title}"), code)
            for pk, number, title, code in data.archive_folders()
        }
        counts = Counter((folder.casefold(), zip_component(code).casefold()) for folder, code in folders.values())
        for event_id, (folder, raw_code) in folders.items():
            code = zip_component(raw_code)
            if counts[folder.casefold(), code.casefold()] > 1:
                suffix = f"~{event_id}"
                code = zip_component(raw_code, limit=100 - len(suffix)) + suffix
            folders[event_id] = folder, code
        paths, used = {}, set()
        total_size = 0
        for pk, event_id, year, half, version, filename, size in data.archive_names():
            total_size += size
            self._check_size(total_size)
            folder, code = folders[event_id]
            period = period_code(year, half)
            raw_name = f"{version}_{filename}"
            name = zip_component(raw_name, limit=150)
            entry = f"{folder}/{code}/{period}/{name}"
            if entry.casefold() in used:
                name = zip_component(raw_name, limit=125)
                entry = f"{folder}/{code}/{period}/~{pk}_{name}"
            used.add(entry.casefold())
            paths[pk] = entry
        return paths, total_size

    def build(self, data, destination):
        paths, evidence_size = self.evidence_entries(data)
        with TemporaryDirectory(dir=destination.parent) as temporary:
            ensure_directory(Path(temporary))
            spreadsheet = Path(temporary) / "report.xlsx"
            ExcelReportBuilder().build(data, spreadsheet, evidence_paths=paths)
            total = spreadsheet.stat().st_size
            self._check_size(total + evidence_size)
            zip_path = Path(temporary) / "evidence.zip"
            with open_private(zip_path) as output, ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
                archive.write(spreadsheet, "report.xlsx")
                for attachment in data.archive_sources():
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
