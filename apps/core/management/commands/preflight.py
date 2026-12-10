from django.core.management.base import BaseCommand, CommandError
from django.utils.translation import gettext as _

from apps.core.preflight import production_checks


class Command(BaseCommand):
    help = "Проверяет настройки рабочей среды."

    def handle(self, *args, **options):
        errors = []
        for issue in production_checks():
            if issue.is_serious():
                errors.append(issue)
            else:
                self.stderr.write(self.style.WARNING(str(issue)))
        if errors:
            raise CommandError("\n".join(str(error) for error in errors))
        self.stdout.write(_("Настройки рабочей среды проверены."))
