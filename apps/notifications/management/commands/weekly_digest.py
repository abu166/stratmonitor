from django.core.management.base import BaseCommand
from django.utils.translation import gettext_lazy as _

from apps.notifications.scheduled import WeeklyDigest


class Command(BaseCommand):
    help = _("Отправляет еженедельную сводку открытых задач.")

    def handle(self, *args, **options):
        WeeklyDigest().run()
