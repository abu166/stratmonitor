from pathlib import Path

from django.conf import settings
from django.db import transaction

from apps.audit.services import AuditLogger
from apps.core.enums import AuditAction
from apps.core.jobs import enqueue, run_job

from .models import Export
from .permissions import exports_with_visible_sources


@transaction.atomic
def request_export(request, export_format, filters, *, previous=None):
    export = Export.objects.create(user=request.user, format=export_format, filters=filters)
    changes = {"format": export.format, **export.filters}
    if previous is not None:
        changes["previous_export_id"] = previous.pk
    AuditLogger.record(AuditAction.EXPORT, export, request=request, changes=changes)
    job = enqueue("generate_export", {"export_id": export.pk}, eager=False)
    if settings.JOBS_EAGER:
        transaction.on_commit(lambda: run_job(job.pk), robust=True)
    return export


def export_path(export):
    if not export.path:
        return None
    root = settings.STORAGE_PRIVATE_ROOT.resolve()
    try:
        path = (root / Path(export.path)).resolve()
        if path.parent == root / "exports" / str(export.user_id) and path.suffix == f".{export.format}":
            return path if path.is_file() else None
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def available_exports(user, exports):
    return exports_with_visible_sources(user, [
        export for export in exports if export.is_complete and export_path(export) is not None
    ])
