from django.core.management.base import BaseCommand, CommandError
from django.utils.translation import gettext as _

from apps.core.retention import cleanup


LABELS = {
    "exports": _("Выгрузки"),
    "imports": _("Импорты"),
    "notifications": _("Прочитанные уведомления"),
    "jobs": _("Завершённые задания"),
    "notification_logs": _("Журналы напоминаний"),
}


class Command(BaseCommand):
    help = "Удаляет данные с истекшим сроком хранения."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help=_("Показать число записей без удаления."))

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        try:
            counts = cleanup(dry_run)
        except (OSError, ValueError):
            raise CommandError(_("Не удалось удалить закрытый файл. Проверьте каталог хранилища.")) from None
        self.stdout.write(_("К удалению:") if dry_run else _("Удалено:"))
        for key, count in counts.items():
            self.stdout.write(f"{LABELS[key]}: {count}")
