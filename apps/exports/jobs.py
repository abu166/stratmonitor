import logging
from itertools import batched
from pathlib import Path
from sqlite3 import SQLITE_LIMIT_VARIABLE_NUMBER
from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.enums import ExportFormat, JobStatus
from apps.core.jobs import fail_job, finish_job
from apps.core.locking import for_update
from apps.core.private_files import private_directory, remove_artifact, remove_workspace

from .archive import EvidenceZipBuilder
from .data import ExportData
from .excel import ExcelReportBuilder
from .models import Export, ExportAttachmentSource, ExportEventSource
from .word import WordReportBuilder


logger = logging.getLogger(__name__)

SOURCE_BATCH_SIZE = 16_000


class GenerateExportJob:
    builders: ClassVar[dict[str, type[ExcelReportBuilder | WordReportBuilder | EvidenceZipBuilder]]] = {
        ExportFormat.XLSX: ExcelReportBuilder, ExportFormat.DOCX: WordReportBuilder, ExportFormat.ZIP: EvidenceZipBuilder,
    }

    @classmethod
    @transaction.atomic
    def start(cls, export_id, job):
        if job is not None and not for_update(job.claim()).first():
            return None, None
        export = for_update(Export.objects.all()).filter(pk=export_id, status=JobStatus.QUEUED).first()
        if export is None:
            return None, None
        export.status = JobStatus.RUNNING
        export.path = (Path("exports") / str(export.user_id) / f"{uuid4()}.{export.format}").as_posix()
        export.save(update_fields=["status", "path", "updated_at"])
        _, workspace = cls._paths(export)
        try:
            private_directory(workspace)
        except OSError as error:
            # Commit the claimed path so failure handling can clean up a partially prepared workspace.
            return export, error
        return export, None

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

    @staticmethod
    def record_sources(export):
        events, attachments = export.source_ids
        features = connection.features
        # Django uses 999 for SQLite even when the actual connection accepts larger statements.
        if connection.vendor == "sqlite":
            previous_limit = features.max_query_params
            features.max_query_params = connection.connection.getlimit(SQLITE_LIMIT_VARIABLE_NUMBER)
        try:
            for ids in batched(events, SOURCE_BATCH_SIZE, strict=False):
                ExportEventSource.objects.bulk_create([ExportEventSource(export_id=export.pk, event_id=pk) for pk in ids])
            for ids in batched(attachments, SOURCE_BATCH_SIZE, strict=False):
                ExportAttachmentSource.objects.bulk_create([
                    ExportAttachmentSource(export_id=export.pk, attachment_id=pk) for pk in ids
                ])
        finally:
            if connection.vendor == "sqlite":
                features.max_query_params = previous_limit

    @classmethod
    def run(cls, export_id, job=None):
        export, preparation_error = cls.start(export_id, job)
        if export is None:
            return fail_job(job) if job is not None else "failed"
        try:
            if preparation_error is not None:
                raise preparation_error
            destination, workspace = cls._paths(export)
            output = workspace / destination.name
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
            cls.record_sources(export)
            output.replace(destination)
            export.sources_recorded = True
        export.status = JobStatus.DONE if output is not None else JobStatus.FAILED
        if output is None:
            export.path, export.sources_recorded = "", False
        export.finished_at = timezone.now()
        export.save(update_fields=["status", "path", "sources_recorded", "error", "finished_at", "updated_at"])
        if job is not None:
            if output is not None:
                finish_job(job)
            else:
                fail_job(job)
        cls.cleanup_after_commit(export.user_id, destination, workspace, discard_output=output is None)
        return export.status

    @staticmethod
    def cleanup_after_commit(user_id, destination, workspace, *, discard_output):
        directory = Path("exports") / str(user_id)
        root = settings.STORAGE_PRIVATE_ROOT

        def cleanup():
            if discard_output:
                try:
                    remove_artifact(destination.relative_to(root), directory)
                except (OSError, ValueError):
                    logger.warning("export_artifact_cleanup_failed")
            try:
                remove_workspace(workspace.relative_to(root), directory)
            except (OSError, ValueError):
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
            cls.cleanup_after_commit(export.user_id, destination, workspace, discard_output=True)
        export.path, export.sources_recorded = "", False
        export.status = status
        export.error = error if status == JobStatus.FAILED else ""
        export.finished_at = timezone.now() if status == JobStatus.FAILED else None
        export.save(update_fields=["status", "path", "sources_recorded", "error", "finished_at", "updated_at"])
        return status

    @classmethod
    def _generate(cls, export, output):
        with ExportData.snapshot(export.user_id, export.filters) as data:
            cls.builders[export.format]().build(data, output)
            export.source_ids = data.source_ids()
