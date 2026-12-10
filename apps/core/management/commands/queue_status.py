import json
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from django.db.models import Count, Min
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.enums import JobStatus
from apps.core.jobs import Job, expired_jobs, terminal_jobs


def queue_status():
    now = timezone.now()
    due = Job.objects.filter(status=JobStatus.QUEUED, run_after__lte=now).aggregate(
        due_depth=Count("pk"), oldest_due=Min("run_after"),
    )
    oldest = due["oldest_due"]
    age = int((now - oldest).total_seconds()) if oldest else None
    expired = expired_jobs(now).count()
    failed = terminal_jobs().filter(
        status=JobStatus.FAILED, completed_at__range=(now - timedelta(hours=24), now),
    ).count()
    return {
        "due_depth": due["due_depth"],
        "oldest_due": oldest.isoformat() if oldest else None,
        "oldest_due_age_seconds": age,
        "expired_leases": expired,
        "failed_last_24h": failed,
        "healthy": (
            due["due_depth"] <= settings.STRATMONITOR["queue_max_due"]
            and (age is None or age <= settings.STRATMONITOR["queue_max_wait_seconds"])
            and not (expired or failed)
        ),
    }


class Command(BaseCommand):
    help = "Показывает состояние очереди для мониторинга."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help=_("Вывести показатели в JSON."))

    def handle(self, *args, **options):
        try:
            status = queue_status()
        except DatabaseError:
            if options["json"]:
                self.stdout.write(json.dumps({"healthy": False, "error": "database_unavailable"}))
            raise CommandError(_("База данных недоступна.")) from None
        if options["json"]:
            self.stdout.write(json.dumps(status))
        else:
            self.stdout.write(_("Готово к обработке: %(due_depth)s. Истёкшие блокировки: %(expired_leases)s. "
                                "Ошибки за 24 часа: %(failed_last_24h)s.") % status)
            self.stdout.write(_("Самое раннее задание: %(oldest)s.") % {"oldest": status["oldest_due"] or "—"})
        if not status["healthy"]:
            raise CommandError(_("Очередь требует внимания."))
