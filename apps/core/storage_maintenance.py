import logging
import os
from datetime import timedelta
from pathlib import Path
from stat import S_ISREG

from django.conf import settings
from django.utils import timezone

from apps.exports.models import Export
from apps.imports.models import ImportBatch
from apps.reports.models import Attachment

from .enums import JobStatus
from .models import PrivateFileDeletion
from .private_files import artifact_path, remove_artifact

logger = logging.getLogger(__name__)


def retry_deletions(ids=None):
    tasks = PrivateFileDeletion.objects.order_by("pk")
    if ids is not None:
        tasks = tasks.filter(pk__in=ids)
    removed = failures = 0
    for task in tasks.iterator(chunk_size=200):
        try:
            remove_artifact(task.path, Path(task.directory))
        except (OSError, ValueError):
            failures += 1
            logger.warning("private_file_deletion_failed", extra={"deletion_id": task.pk})
        else:
            removed += tasks.filter(pk=task.pk).delete()[0]
    return removed, failures


def storage_discrepancies():
    root = settings.STORAGE_PRIVATE_ROOT.resolve()
    attachments = Attachment.objects.order_by("pk").values_list("pk", "path")
    referenced = set(Attachment.objects.values_list("path", flat=True))
    referenced.update(Export.objects.exclude(path="").values_list("path", flat=True))
    referenced.update(ImportBatch.objects.values_list("path", flat=True))
    referenced.update(PrivateFileDeletion.objects.values_list("path", flat=True))
    workspaces = {
        f"{path}.work" for path in Export.objects.filter(status=JobStatus.RUNNING).exclude(path="")
        .values_list("path", flat=True)
    }
    cutoff = orphan_cutoff()

    for folder, dirs, files in os.walk(root, followlinks=False):
        directory = Path(folder)
        dirs[:] = sorted(name for name in dirs if (directory / name).relative_to(root).as_posix() not in workspaces)
        for name in sorted(files):
            path = directory / name
            relative = path.relative_to(root).as_posix()
            if relative in referenced:
                continue
            if old_regular_file(path, cutoff):
                yield "orphan", relative, None

    for pk, relative in attachments.iterator(chunk_size=200):
        try:
            path = (root / relative).resolve()
            present = path.is_relative_to(root) and path.is_file()
        except (OSError, RuntimeError, ValueError):
            present = False
        if not present:
            yield "missing", relative, pk


def orphan_cutoff():
    return (timezone.now() - timedelta(hours=24)).timestamp()


def old_regular_file(path, cutoff):
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    return S_ISREG(metadata.st_mode) and metadata.st_mtime < cutoff


def remove_orphan(relative):
    # Recheck references before unlinking, including paths queued for durable deletion.
    if any(model.objects.filter(path=relative).exists()
           for model in (Attachment, Export, ImportBatch, PrivateFileDeletion)):
        return False
    path = artifact_path(relative, Path(relative).parent)
    if not old_regular_file(path, orphan_cutoff()):
        return False
    path.unlink(missing_ok=True)
    return True
