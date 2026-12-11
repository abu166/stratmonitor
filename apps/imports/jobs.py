from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpRequest
from django.utils.translation import gettext as _

from apps.core.authz import authorize
from apps.core.enums import JobStatus
from apps.core.jobs import IMPORT_JOBS, Job, enqueue, finish_job, run_job
from apps.core.locking import for_update
from apps.core.ratelimit import client_ip

from .commit import ImportCommitter, ImportPreviewConflict, check_preview_key
from .models import ImportBatch
from .permissions import can_import
from .services import build_preview, check_mapping, preview_failure, read_preview_table

PREVIEW_JOB = "build_import_preview"
COMMIT_JOB = "commit_import"
ACTIVE = (JobStatus.QUEUED, JobStatus.RUNNING)


def import_job(batch):
    job_id = batch.summary.get("work_job")
    return Job.objects.filter(pk=job_id, name__in=IMPORT_JOBS).first() if job_id else None


def request_preview(request, batch, mapping_key):
    check_mapping(request.user, batch, mapping_key)
    threshold = settings.STRATMONITOR["import_queue_threshold"]
    queued = batch.summary.get("queue_preview")
    table = None
    if queued is None:
        try:
            table = read_preview_table(batch, stop_after=threshold + 1)
        except ValidationError as error:
            raise preview_failure(batch, mapping_key, error) from error
        queued = len(table.rows) > threshold
    if queued:
        return schedule_import(request, batch, PREVIEW_JOB, mapping_key=str(mapping_key))
    build_preview(request.user, batch, mapping_key, table=table)
    return None


def request_commit(request, batch, **values):
    count = batch.summary.get("row_count")
    if count is None:
        count = batch.rows.count()
    if count > settings.STRATMONITOR["import_queue_threshold"]:
        return schedule_import(
            request, batch, COMMIT_JOB, preview_key=str(values["preview_key"]), apply_statuses=values["apply_statuses"],
        )
    ImportCommitter(request).commit(batch, **values)
    return None


def check_import_job_version(user, batch, name, values):
    if name == PREVIEW_JOB:
        check_mapping(user, batch, values["mapping_key"])
    else:
        check_preview_key(batch, values["preview_key"], conflict=ImportPreviewConflict)


@transaction.atomic
def schedule_import(request, batch, name, **values):
    batch = for_update(ImportBatch.objects.all()).get(pk=batch.pk, user=request.user)
    authorize(request.user, can_import, batch)
    check_import_job_version(request.user, batch, name, values)
    previous = import_job(batch)
    if previous and previous.status in ACTIVE:
        return previous
    job = enqueue(name, {
        "batch_id": batch.pk, "user_id": request.user.pk, "values": values,
        "ip": client_ip(request), "user_agent": request.headers.get("User-Agent", "")[:1000],
    }, eager=False)
    batch.summary.pop("work_error", None)
    batch.summary.pop("work_conflict", None)
    batch.summary["work_job"] = job.pk
    batch.save(update_fields=["summary", "updated_at"])
    if settings.JOBS_EAGER:
        transaction.on_commit(lambda: run_job(job.pk), robust=True)
    return job


@transaction.atomic
def apply_job(job, batch, request, values, table):
    batch = for_update(ImportBatch.objects.all()).get(pk=batch.pk, user_id=request.user.pk)
    if batch.summary.get("work_job") != job.pk:
        return "superseded" if finish_job(job) else "lease_lost"
    check_import_job_version(request.user, batch, job.name, values)
    if job.name == PREVIEW_JOB:
        build_preview(request.user, batch, values["mapping_key"], table=table)
    else:
        ImportCommitter(request).commit(batch, **values)
    if not finish_job(job):
        transaction.set_rollback(True)
        return "lease_lost"
    return "done"


def run_import(job):
    payload = job.payload
    batch = ImportBatch.objects.select_related("user").filter(
        pk=payload["batch_id"], user_id=payload["user_id"], summary__work_job=job.pk,
    ).first()
    if batch is None:
        return "superseded" if finish_job(job) else "lease_lost"
    request = HttpRequest()
    request.user = batch.user
    request.META.update(REMOTE_ADDR=payload["ip"] or "", HTTP_USER_AGENT=payload["user_agent"])
    values = payload["values"]
    try:
        authorize(request.user, can_import, batch)
        check_import_job_version(request.user, batch, job.name, values)
        table = read_preview_table(batch) if job.name == PREVIEW_JOB else None
        return apply_job(job, batch, request, values, table)
    except (IntegrityError, PermissionDenied, ValidationError) as error:
        if isinstance(error, PermissionDenied):
            message = _("Доступ к импорту отозван.")
        else:
            message = " ".join((ImportPreviewConflict() if isinstance(error, IntegrityError) else error).messages)
        record_job_error(job, batch, message, conflict=isinstance(error, (IntegrityError, ImportPreviewConflict)))
        raise


@transaction.atomic
def record_job_error(job, batch, message, *, conflict=False):
    if not for_update(job.claim()).exists():
        return
    current = for_update(ImportBatch.objects.all()).filter(pk=batch.pk, summary__work_job=job.pk).first()
    if current is not None:
        current.summary["work_error"] = str(message)[:1000]
        current.summary["work_conflict"] = conflict
        current.save(update_fields=["summary", "updated_at"])
