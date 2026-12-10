from signal import SIGTERM, signal
from threading import Event
from time import monotonic

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from apps.core.enums import JobStatus
from apps.core.jobs import Job, expired_jobs, recover_job, run_job
from apps.core.ratelimit import prune_expired_buckets
from apps.notifications.services import enqueue_pending_mail


class Command(BaseCommand):
    help = "Обрабатывает задания из очереди."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Обработать доступные задания и завершиться.")

    def handle(self, *args, **options):
        stop = Event()
        if options["once"]:
            self.work(stop, once=True)
            return
        previous = signal(SIGTERM, lambda *_: stop.set())
        try:
            self.work(stop, once=False)
        finally:
            signal(SIGTERM, previous)

    @staticmethod
    def work(stop, *, once):
        next_prune = monotonic()
        while not stop.is_set():
            close_old_connections()
            if monotonic() >= next_prune:
                prune_expired_buckets()
                next_prune = monotonic() + 60
            for pk in list(expired_jobs().order_by("pk").values_list("pk", flat=True)[:100]):
                recover_job(pk)
            enqueue_pending_mail()
            ids = list(Job.objects.filter(
                status=JobStatus.QUEUED, run_after__lte=timezone.now(),
            ).order_by("run_after", "pk").values_list("pk", flat=True)[:100])
            for pk in ids:
                if stop.is_set():
                    return
                run_job(pk, renew_lease=True)
            if not ids:
                if once:
                    return
                stop.wait(2)
