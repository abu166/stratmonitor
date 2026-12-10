from datetime import timedelta

from django.db import models
from django.utils import timezone

from .enums import JobStatus


class Job(models.Model):
    name = models.CharField(max_length=80)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=12, choices=JobStatus, default=JobStatus.QUEUED)
    attempts = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)
    run_after = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "jobs"
        indexes = [models.Index(fields=["status", "run_after"], name="job_queue_scan")]


def enqueue(name, payload):
    from django.conf import settings

    job = Job.objects.create(name=name, payload=payload)
    if settings.JOBS_EAGER:
        run_job(job.pk)
    return job


def run_job(pk):
    from django.db.models import F

    claimed = Job.objects.filter(pk=pk, status=JobStatus.QUEUED, run_after__lte=timezone.now()).update(
        status=JobStatus.RUNNING, attempts=F("attempts") + 1,
    )
    if not claimed:
        return
    job = Job.objects.get(pk=pk)
    try:
        if job.name == "send_mail":
            from apps.notifications.services import send_notification_mail

            send_notification_mail(job.payload.get("user_id"), job.payload.get("notification_id"))
        elif job.name == "send_password_link":
            from apps.accounts.services import send_password_link_mail

            send_password_link_mail(**job.payload)
        elif job.name == "generate_export":
            from apps.exports.jobs import GenerateExportJob

            GenerateExportJob.run(**job.payload)
        else:
            raise ValueError(f"Unknown job name: {job.name}")
    except Exception as error:
        job.status = JobStatus.FAILED
        job.error = str(error)[:2000]
        if job.name in {"send_mail", "send_password_link"} and job.attempts < 3:
            job.status = JobStatus.QUEUED
            job.run_after = timezone.now() + timedelta(minutes=job.attempts)
    else:
        job.status = JobStatus.DONE
        job.error = ""
        job.payload = {}
    job.save(update_fields=["status", "error", "run_after", "payload"])
