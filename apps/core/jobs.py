import logging
from contextlib import contextmanager
from datetime import timedelta
from threading import Event as StopSignal, Thread
from time import monotonic

from django.conf import settings
from django.db import DatabaseError, connections, models, transaction
from django.db.models import F, Q
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.translation import gettext as _

from .enums import JobStatus
from .locking import for_update

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 3
MAIL_JOBS = {"send_mail", "send_password_link"}
EXPORT_JOBS = {"generate_export"}
IMPORT_JOBS = {"build_import_preview", "commit_import"}
KNOWN_JOBS = MAIL_JOBS | EXPORT_JOBS | IMPORT_JOBS
TERMINAL_STATUSES = (JobStatus.DONE, JobStatus.FAILED)


class Job(models.Model):
    name = models.CharField(max_length=80)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=12, choices=JobStatus, default=JobStatus.QUEUED)
    attempts = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)
    run_after = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    locked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "jobs"
        constraints = [models.CheckConstraint(condition=Q(status__in=JobStatus.values), name="job_valid_status")]
        indexes = [
            models.Index(fields=["status", "run_after"], name="job_queue_scan"),
            models.Index(fields=["name", "status", "run_after"], name="job_named_queue_scan"),
            models.Index(fields=["status", "locked_until"], name="job_claim_scan"),
        ]

    def __str__(self):
        return _("Задача №%(id)s — %(status)s") % {"id": self.pk, "status": self.get_status_display()}

    def claim(self):
        return Job.objects.filter(pk=self.pk, status=JobStatus.RUNNING, attempts=self.attempts)


def enqueue(name, payload, *, eager=True):
    job = Job.objects.create(name=name, payload=payload)
    if eager and settings.JOBS_EAGER:
        run_job(job.pk)
    return job


def terminal_jobs():
    # Older rows predate finished_at. Their only historical time is the last scheduled attempt.
    return Job.objects.filter(status__in=TERMINAL_STATUSES).alias(completed_at=Coalesce("finished_at", "run_after"))


def expired_jobs(now=None):
    return Job.objects.filter(status=JobStatus.RUNNING).filter(
        Q(locked_until__isnull=True) | Q(locked_until__lte=now or timezone.now()),
    )


@transaction.atomic
def recover_job(pk):
    job = for_update(expired_jobs()).filter(pk=pk).first()
    if job is None:
        return
    job.status = JobStatus.FAILED if job.attempts >= MAX_ATTEMPTS else JobStatus.QUEUED
    job.error = "lease_expired"
    job.run_after = timezone.now()
    job.locked_until = None
    if job.name == "generate_export":
        from apps.exports.jobs import GenerateExportJob

        job.status = GenerateExportJob.recover(
            job.payload.get("export_id"), job.status, _("Время обработки задания истекло."),
        )
    if job.status == JobStatus.DONE:
        job.payload, job.error = {}, ""
    job.finished_at = job.run_after if job.status in TERMINAL_STATUSES else None
    job.save(update_fields=["status", "error", "run_after", "locked_until", "payload", "finished_at"])
    if job.finished_at is not None:
        clear_mail_flag(job)
    log_attempt(job, f"lease_expired_{job.status}", None, level=logging.ERROR)


@contextmanager
def heartbeat(job, enabled):
    if not enabled:
        yield
        return
    stop = StopSignal()

    def renew():
        try:
            while not stop.wait(LEASE.total_seconds() / 3):
                try:
                    now = timezone.now()
                    if not job.claim().filter(locked_until__gt=now).update(locked_until=now + LEASE):
                        return
                except DatabaseError:
                    log_attempt(job, "lease_renewal_failed", None, level=logging.ERROR)
        finally:
            connections.close_all()

    thread = Thread(target=renew, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


@transaction.atomic
def claim_job(pk):
    now = timezone.now()
    claimed = Job.objects.filter(pk=pk, status=JobStatus.QUEUED, run_after__lte=now).update(
        status=JobStatus.RUNNING, attempts=F("attempts") + 1, locked_until=now + LEASE,
    )
    if claimed:
        return Job.objects.get(pk=pk)


def run_job(pk, *, renew_lease=False):
    job = claim_job(pk)
    if job is None:
        return
    started = monotonic()
    with heartbeat(job, renew_lease):
        try:
            result = dispatch(job)
        except Exception:
            outcome = fail_job(job)
            log_attempt(job, outcome, started, level=logging.ERROR)
        else:
            outcome = result if result is not None else ("done" if finish_job(job) else "lease_lost")
            log_attempt(job, outcome, started, level=logging.ERROR if outcome == JobStatus.FAILED else logging.INFO)


def log_attempt(job, outcome, started, *, level):
    logger.log(level, "job_attempt", extra={
        "event": "job_attempt", "job_id": job.pk, "kind": job.name if job.name in KNOWN_JOBS else "unknown",
        "outcome": outcome, "duration_ms": round((monotonic() - started) * 1000, 2) if started is not None else None,
    })


@transaction.atomic
def fail_job(job):
    now = timezone.now()
    retry = job.name in MAIL_JOBS and job.attempts < MAX_ATTEMPTS
    status = JobStatus.QUEUED if retry else JobStatus.FAILED
    code = "mail_delivery_failed" if job.name in MAIL_JOBS else "handler_failed"
    if job.name == "generate_export":
        from apps.exports.jobs import GenerateExportJob

        if not for_update(job.claim()).exists():
            return "lease_lost"
        status = GenerateExportJob.recover(job.payload.get("export_id"), status, _("Не удалось сформировать выгрузку."))
        if status == JobStatus.DONE:
            return "done" if finish_job(job) else "lease_lost"

    updated = job.claim().update(
        status=status, error=code, locked_until=None, finished_at=None if retry else now,
        run_after=now + timedelta(minutes=job.attempts) if retry else job.run_after,
    )
    if not updated:
        return "lease_lost"
    if not retry:
        clear_mail_flag(job)
    return "retry" if retry else "failed"


def dispatch(job):
    if job.name == "send_mail":
        from apps.notifications.services import send_notification_mail

        send_notification_mail(
            job.payload.get("user_id"), job.payload.get("notification_id"), mandatory=job.payload.get("mandatory", False),
        )
    elif job.name == "send_password_link":
        from apps.accounts.services import send_password_link_mail

        send_password_link_mail(**job.payload)
    elif job.name == "generate_export":
        from apps.exports.jobs import GenerateExportJob

        return GenerateExportJob.run(**job.payload, job=job)
    elif job.name in IMPORT_JOBS:
        from apps.imports.jobs import run_import

        return run_import(job)
    else:
        raise ValueError(f"Unknown job name: {job.name}")


@transaction.atomic
def finish_job(job):
    finished = job.claim().update(
        status=JobStatus.DONE, payload={}, error="", locked_until=None, finished_at=timezone.now(),
    )
    if finished:
        clear_mail_flag(job)
    return finished


def clear_mail_flag(job):
    if job.name == "send_mail":
        from apps.notifications.models import Notification

        Notification.objects.filter(mail_job=job).update(mail_mandatory=None)
