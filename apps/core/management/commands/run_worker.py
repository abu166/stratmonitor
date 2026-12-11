from signal import SIGTERM, signal
from threading import Event
from time import monotonic

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from apps.core.enums import JobStatus
from apps.core.jobs import EXPORT_JOBS, IMPORT_JOBS, MAIL_JOBS, Job, expired_jobs, recover_job, run_job
from apps.core.ratelimit import prune_expired_buckets
from apps.notifications.services import enqueue_pending_mail


QUEUES = {"mail": MAIL_JOBS, "exports": EXPORT_JOBS, "imports": IMPORT_JOBS}


class Command(BaseCommand):
    help = "Обрабатывает задания из очереди."

    def add_arguments(self, parser):
        parser.add_argument("--queue", choices=["all", *QUEUES], default="all", help="Очередь заданий.")
        parser.add_argument("--once", action="store_true", help="Обработать доступные задания и завершиться.")

    def handle(self, *args, **options):
        stop = Event()
        if options["once"]:
            self.work(stop, once=True, queue=options["queue"])
            return
        previous = signal(SIGTERM, lambda *_: stop.set())
        try:
            self.work(stop, once=False, queue=options["queue"])
        finally:
            signal(SIGTERM, previous)

    @staticmethod
    def work(stop, *, once, queue="all"):
        names = {"name__in": QUEUES[queue]} if queue != "all" else {}
        serves_mail = queue in {"mail", "all"}
        next_prune = monotonic()
        while not stop.is_set():
            close_old_connections()
            if serves_mail and monotonic() >= next_prune:
                prune_expired_buckets()
                next_prune = monotonic() + 60
            for pk in list(expired_jobs().filter(**names).order_by("pk").values_list("pk", flat=True)[:100]):
                recover_job(pk)
            if serves_mail:
                enqueue_pending_mail()
            ids = list(Job.objects.filter(
                status=JobStatus.QUEUED, run_after__lte=timezone.now(), **names,
            ).order_by("run_after", "pk").values_list("pk", flat=True)[:100])
            for pk in ids:
                if stop.is_set():
                    return
                run_job(pk, renew_lease=True)
            if not ids:
                if once:
                    return
                stop.wait(2)
