from django.core.management.base import BaseCommand, CommandError
from django.utils.translation import gettext as _

from apps.core.preflight import production_checks


class Command(BaseCommand):
    help = "Проверяет настройки рабочей среды."

    def handle(self, *args, **options):
        errors = production_checks()
        if errors:
            raise CommandError("\n".join(str(error) for error in errors))
        self.stdout.write(_("Настройки рабочей среды проверены."))
