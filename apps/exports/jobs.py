from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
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
    def run(cls, export_id):
        running = Export.objects.filter(pk=export_id, status=JobStatus.QUEUED)
        if not running.update(status=JobStatus.RUNNING, updated_at=timezone.now()):
            return
        export = Export.objects.select_related("user").get(pk=export_id)
        try:
            if not can_export(export.user, export):
                raise ValidationError(_("Доступ к выгрузке отозван."))
            cls._generate(export)
        except Exception as error:
            export.status = JobStatus.FAILED
            export.error = " ".join(error.messages) if isinstance(error, ValidationError) else _(
                "Не удалось сформировать выгрузку.",
            )
            raise
        else:
            export.status = JobStatus.DONE
        finally:
            export.finished_at = timezone.now()
            export.save(update_fields=["status", "path", "source_scope", "error", "finished_at", "updated_at"])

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
