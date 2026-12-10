from time import sleep

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from apps.core.enums import JobStatus
from apps.core.jobs import Job, run_job


class Command(BaseCommand):
    help = "Обрабатывает задания из очереди."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Обработать доступные задания и завершиться.")

    def handle(self, *args, **options):
        while True:
            close_old_connections()
            ids = list(Job.objects.filter(
                status=JobStatus.QUEUED, run_after__lte=timezone.now(),
            ).order_by("run_after", "pk").values_list("pk", flat=True)[:100])
            for pk in ids:
                run_job(pk)
            if not ids:
                if options["once"]:
                    return
                sleep(2)
