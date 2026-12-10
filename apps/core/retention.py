from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.exports.models import Export
from apps.imports.models import ImportBatch
from apps.notifications.models import Notification, NotificationLog

from .enums import ImportStatus
from .jobs import TERMINAL_STATUSES, terminal_jobs
from .private_files import remove_artifact

BATCH_SIZE = 200


def artifact_remover(folder):
    def remove(rows):
        for row in rows:
            remove_artifact(row.path, Path(folder) / str(row.user_id))

    return remove


def clear_notification_mail(rows):
    Notification.objects.filter(mail_job__in=rows).update(mail_mandatory=None)


def delete_batches(query, *, before_delete=None):
    total = 0
    lock_scope = ("self",) if connection.features.has_select_for_update_of else ()
    while True:
        with transaction.atomic():
            rows = list(query.order_by("pk").select_for_update(of=lock_scope)[:BATCH_SIZE])
            if not rows:
                return total
            if before_delete is not None:
                before_delete(rows)
            query.model.objects.filter(pk__in=[row.pk for row in rows]).delete()
            total += len(rows)


def retention_queries():
    now = timezone.now()
    defaults = settings.STRATMONITOR["retention_days"]
    cutoffs = {key: now - timedelta(days=days) for key, days in defaults.items() if days > 0}
    if "exports" in cutoffs:
        exports = Export.objects.filter(status__in=TERMINAL_STATUSES).alias(
            completed_at=Coalesce("finished_at", "updated_at"),
        )
        yield "exports", exports.filter(completed_at__lt=cutoffs["exports"]), artifact_remover("exports")
    if "imports" in cutoffs:
        yield "imports", ImportBatch.objects.filter(
            status__in=(ImportStatus.COMMITTED, ImportStatus.FAILED), updated_at__lt=cutoffs["imports"],
        ), artifact_remover("imports")
    if "notifications" in cutoffs:
        yield "notifications", Notification.objects.filter(
            read_at__lt=cutoffs["notifications"], mail_mandatory__isnull=True,
        ), None
    if "jobs" in cutoffs:
        yield "jobs", terminal_jobs().filter(completed_at__lt=cutoffs["jobs"]), clear_notification_mail
    if "notification_logs" in cutoffs:
        local_date = timezone.localdate(cutoffs["notification_logs"])
        yield "notification_logs", NotificationLog.objects.filter(
            sent_on__lt=local_date, event_report__reporting_period__closed_at__lt=now,
        ), None


def cleanup(dry_run):
    counts = {}
    for key, query, handler in retention_queries():
        if dry_run:
            counts[key] = query.count()
        else:
            counts[key] = delete_batches(query, before_delete=handler)
    return counts
