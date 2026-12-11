from django.core.management.base import BaseCommand, CommandError
from django.utils.translation import gettext as _

from apps.core.storage_maintenance import retry_deletions


class Command(BaseCommand):
    help = "Повторяет отложенное удаление файлов из закрытого хранилища."

    def handle(self, *args, **options):
        removed, remaining = retry_deletions()
        self.stdout.write(_("Обработано записей: %(count)s") % {"count": removed})
        if remaining:
            raise CommandError(_("Не удалось удалить файлов: %(count)s") % {"count": remaining})
