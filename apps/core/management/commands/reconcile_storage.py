from django.core.management.base import BaseCommand, CommandError
from django.utils.translation import gettext as _

from apps.core.storage_maintenance import remove_orphan, storage_discrepancies


class Command(BaseCommand):
    help = "Проверяет соответствие закрытого хранилища записям базы данных."

    def add_arguments(self, parser):
        parser.add_argument("--delete-orphans", action="store_true", help=_("Удалить файлы без записи в базе данных."))

    def handle(self, *args, **options):
        failures = 0
        for kind, path, pk in storage_discrepancies():
            if kind == "missing":
                self.stdout.write(_("Файл документа %(id)s отсутствует: %(path)s") % {"id": pk, "path": path})
                continue
            self.stdout.write(_("Файл без записи в базе данных: %(path)s") % {"path": path})
            if options["delete_orphans"]:
                try:
                    if remove_orphan(path):
                        self.stdout.write(_("Удалён файл: %(path)s") % {"path": path})
                except (OSError, ValueError):
                    failures += 1
        if failures:
            raise CommandError(_("Не удалось удалить файлов: %(count)s") % {"count": failures})
