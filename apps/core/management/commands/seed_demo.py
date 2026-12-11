from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.demo import PASSWORD, seed_departments, seed_periods, seed_plan, seed_users
from apps.core.demo_reports import seed_personal_events, seed_reports
from apps.reports.files import AttachmentStorage


class Command(BaseCommand):
    help = _("Создаёт демонстрационные данные СтратМонитора.")

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help=_("Разрешить запуск с DEBUG=False."))
        parser.add_argument("--reset", action="store_true", help=_("Восстановить исходные значения демонстрационных записей."))

    def handle(self, *args, **options):
        if not settings.DEBUG and not options["force"]:
            raise CommandError(_("Для запуска требуется DEBUG=True или ключ --force."))
        reset = options["reset"]
        if reset and connection.vendor != "sqlite" and not settings.DEBUG:
            raise CommandError(_("Восстановление демонстрационных данных вне SQLite требует DEBUG=True."))
        now = timezone.now()
        with AttachmentStorage.cleanup_on_error() as paths, transaction.atomic():
            departments = seed_departments(reset)
            accounts = seed_users(departments, reset)
            events = seed_plan(departments, accounts, reset)
            seed_periods(reset)
            seed_reports(events, accounts, reset, paths, now=now)
            seed_personal_events(accounts, reset, now=now)
        self.stdout.write(self.style.SUCCESS(_("Демонстрационные данные готовы.")))
        for user in accounts.values():
            self.stdout.write(f"{user.email} / {PASSWORD}")
