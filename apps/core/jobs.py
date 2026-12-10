import logging
from contextlib import contextmanager
from datetime import timedelta
from threading import Event as StopSignal, Thread

from django.conf import settings
from django.db import DatabaseError, connections, models, transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext as _

from .enums import JobStatus

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 3


class Job(models.Model):
    name = models.CharField(max_length=80)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=12, choices=JobStatus, default=JobStatus.QUEUED)
    attempts = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)
    run_after = models.DateTimeField(default=timezone.now)
    locked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "jobs"
        constraints = [models.CheckConstraint(condition=Q(status__in=JobStatus.values), name="job_valid_status")]
        indexes = [
            models.Index(fields=["status", "run_after"], name="job_queue_scan"),
            models.Index(fields=["status", "locked_until"], name="job_claim_scan"),
        ]

    def claim(self):
        return Job.objects.filter(pk=self.pk, status=JobStatus.RUNNING, attempts=self.attempts)


def enqueue(name, payload, *, eager=True):
    job = Job.objects.create(name=name, payload=payload)
    if eager and settings.JOBS_EAGER:
        run_job(job.pk)
    return job


def expired_jobs():
    return Job.objects.filter(status=JobStatus.RUNNING).filter(
        Q(locked_until__isnull=True) | Q(locked_until__lte=timezone.now()),
    )


@transaction.atomic
def recover_job(pk):
    job = expired_jobs().select_for_update().filter(pk=pk).first()
    if job is None:
        return
    job.status = JobStatus.FAILED if job.attempts >= MAX_ATTEMPTS else JobStatus.QUEUED
    job.error = _("Время обработки задания истекло.")
    job.run_after = timezone.now()
    job.locked_until = None
    if job.name == "generate_export":
        from apps.exports.jobs import GenerateExportJob

        job.status = GenerateExportJob.recover(job.payload.get("export_id"), job.status, job.error)
    if job.status == JobStatus.DONE:
        job.payload, job.error = {}, ""
    job.save(update_fields=["status", "error", "run_after", "locked_until", "payload"])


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
                    logger.exception("Не удалось продлить обработку задания %s", job.pk)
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
    with heartbeat(job, renew_lease):
        try:
            dispatch(job)
        except Exception as error:
            status = JobStatus.FAILED
            run_after = job.run_after
            if job.name in {"send_mail", "send_password_link"} and job.attempts < MAX_ATTEMPTS:
                status = JobStatus.QUEUED
                run_after = timezone.now() + timedelta(minutes=job.attempts)
            job.claim().update(status=status, error=str(error)[:2000], run_after=run_after, locked_until=None)
        else:
            finish_job(job)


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

        GenerateExportJob.run(**job.payload, job=job)
    else:
        raise ValueError(f"Unknown job name: {job.name}")


@transaction.atomic
def finish_job(job):
    finished = job.claim().update(status=JobStatus.DONE, payload={}, error="", locked_until=None)
    if finished and job.name == "send_mail":
        from apps.notifications.models import Notification

        Notification.objects.filter(mail_job=job).update(mail_mandatory=None)
