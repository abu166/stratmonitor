from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.enums import ExportFormat, JobStatus

from .archive import EvidenceZipBuilder
from .data import ExportData
from .excel import ExcelReportBuilder
from .models import Export
from .permissions import can_export
from .word import WordReportBuilder


class GenerateExportJob:
    builders = {ExportFormat.XLSX: ExcelReportBuilder, ExportFormat.DOCX: WordReportBuilder,
                ExportFormat.ZIP: EvidenceZipBuilder}

    @classmethod
    @transaction.atomic
    def start(cls, export_id, job):
        if job is not None and not job.claim().select_for_update().first():
            return None
        running = Export.objects.filter(pk=export_id, status=JobStatus.QUEUED)
        if running.update(status=JobStatus.RUNNING, updated_at=timezone.now()):
            return Export.objects.select_related("user").get(pk=export_id)
        return None

    @classmethod
    def run(cls, export_id, job=None):
        export = cls.start(export_id, job)
        if export is None:
            return
        try:
            if not can_export(export.user, export):
                raise ValidationError(_("Доступ к выгрузке отозван."))
            cls._generate(export)
        except Exception as error:
            export.status = JobStatus.FAILED
            export.error = " ".join(error.messages) if isinstance(error, ValidationError) else _(
                "Не удалось сформировать выгрузку.",
            )
            cls.finish(export, job)
            raise
        else:
            export.status = JobStatus.DONE
            cls.finish(export, job)

    @staticmethod
    @transaction.atomic
    def finish(export, job):
        if job is not None and not job.claim().select_for_update().first():
            if export.path:
                (settings.STORAGE_PRIVATE_ROOT / export.path).unlink(missing_ok=True)
            return
        export.finished_at = timezone.now()
        export.save(update_fields=["status", "path", "source_scope", "error", "finished_at", "updated_at"])

    @staticmethod
    def recover(export_id, status, error):
        export = Export.objects.select_for_update().filter(pk=export_id).first()
        if export is None:
            return JobStatus.FAILED
        if export.status in {JobStatus.DONE, JobStatus.FAILED}:
            return export.status
        export.status = status
        export.error = error if status == JobStatus.FAILED else ""
        export.finished_at = timezone.now() if status == JobStatus.FAILED else None
        export.save(update_fields=["status", "error", "finished_at", "updated_at"])
        return status

    @classmethod
    def _generate(cls, export):
        data = ExportData(export.user, export.filters)
        relative = Path("exports") / str(export.user_id) / f"{uuid4()}.{export.format}"
        destination = settings.STORAGE_PRIVATE_ROOT / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=destination.parent) as temporary:
            output = Path(temporary) / destination.name
            cls.builders[export.format]().build(data, output)
            output.replace(destination)
        export.path = relative.as_posix()
        export.source_scope = {
            "events": sorted({result.event.pk for result in data.results}),
            "attachments": sorted({attachment.pk for _, attachment in data.evidence()}),
        }
