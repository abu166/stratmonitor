import logging
from pathlib import Path
from shutil import rmtree
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.enums import ExportFormat, JobStatus
from apps.core.jobs import fail_job, finish_job
from apps.core.locking import for_update
from apps.core.private_files import private_directory

from .archive import EvidenceZipBuilder
from .data import ExportData
from .excel import ExcelReportBuilder
from .models import Export
from .word import WordReportBuilder


logger = logging.getLogger(__name__)


class GenerateExportJob:
    builders = {ExportFormat.XLSX: ExcelReportBuilder, ExportFormat.DOCX: WordReportBuilder,
                ExportFormat.ZIP: EvidenceZipBuilder}

    @classmethod
    @transaction.atomic
    def start(cls, export_id, job):
        if job is not None and not for_update(job.claim()).first():
            return None
        export = for_update(Export.objects.all()).filter(pk=export_id, status=JobStatus.QUEUED).first()
        if export is not None:
            export.status = JobStatus.RUNNING
            export.path = (Path("exports") / str(export.user_id) / f"{uuid4()}.{export.format}").as_posix()
            export.save(update_fields=["status", "path", "updated_at"])
        return export

    @staticmethod
    def _lock_attempt(export, job):
        if job is not None and not for_update(job.claim()).first():
            return False
        return for_update(Export.objects.all()).filter(
            pk=export.pk, status=JobStatus.RUNNING, path=export.path,
        ).first() is not None

    @staticmethod
    def _paths(export):
        destination = settings.STORAGE_PRIVATE_ROOT / export.path
        return destination, destination.with_name(f"{destination.name}.work")

    @classmethod
    @transaction.atomic
    def prepare(cls, export, job):
        if not cls._lock_attempt(export, job):
            return None
        destination, workspace = cls._paths(export)
        private_directory(workspace)
        return workspace / destination.name

    @classmethod
    def run(cls, export_id, job=None):
        export = cls.start(export_id, job)
        if export is None:
            return fail_job(job) if job is not None else "failed"
        try:
            output = cls.prepare(export, job)
            if output is None:
                return "lease_lost"
            cls._generate(export, output)
            return cls.finish(export, job, output=output)
        except Exception as error:
            export.error = " ".join(error.messages) if isinstance(error, ValidationError) else _(
                "Не удалось сформировать выгрузку.",
            )
            result = cls.finish(export, job)
            if job is None:
                raise
            return result

    @classmethod
    @transaction.atomic
    def finish(cls, export, job, *, output=None):
        if not cls._lock_attempt(export, job):
            return "lease_lost"
        destination, workspace = cls._paths(export)
        if output is not None:
            output.replace(destination)
        export.status = JobStatus.DONE if output is not None else JobStatus.FAILED
        if output is None:
            export.path, export.source_scope = "", {}
        export.finished_at = timezone.now()
        export.save(update_fields=["status", "path", "source_scope", "error", "finished_at", "updated_at"])
        if job is not None:
            if output is not None:
                finish_job(job)
            else:
                fail_job(job)
        cls.cleanup_after_commit(destination, workspace, discard_output=output is None)
        return export.status

    @staticmethod
    def cleanup_after_commit(destination, workspace, *, discard_output):
        def cleanup():
            if discard_output:
                try:
                    destination.unlink(missing_ok=True)
                except OSError:
                    logger.warning("export_artifact_cleanup_failed")
            try:
                rmtree(workspace)
            except FileNotFoundError:
                pass
            except OSError:
                logger.warning("export_workspace_cleanup_failed")

        transaction.on_commit(cleanup, robust=True)

    @classmethod
    def recover(cls, export_id, status, error):
        export = for_update(Export.objects.all()).filter(pk=export_id).first()
        if export is None:
            return JobStatus.FAILED
        if export.status in {JobStatus.DONE, JobStatus.FAILED}:
            return export.status
        if export.path:
            destination, workspace = cls._paths(export)
            cls.cleanup_after_commit(destination, workspace, discard_output=True)
        export.path, export.source_scope = "", {}
        export.status = status
        export.error = error if status == JobStatus.FAILED else ""
        export.finished_at = timezone.now() if status == JobStatus.FAILED else None
        export.save(update_fields=["status", "path", "source_scope", "error", "finished_at", "updated_at"])
        return status

    @classmethod
    def _generate(cls, export, output):
        data = ExportData.materialize(export.user_id, export.filters)
        cls.builders[export.format]().build(data, output)
        export.source_scope = {
            "events": sorted({result.event.pk for result in data.results}),
            "attachments": sorted({attachment.pk for _, attachment in data.evidence()}),
        }
