from django.core.management.base import BaseCommand
from django.utils.translation import gettext_lazy as _

from apps.notifications.scheduled import DeadlineLadder


class Command(BaseCommand):
    help = _("Отправляет напоминания о сроках отчётов и просрочке.")

    def handle(self, *args, **options):
        DeadlineLadder().run()
