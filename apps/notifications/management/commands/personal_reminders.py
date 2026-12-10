from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.calendar_app.models import PersonalEvent
from apps.notifications.models import PERSONAL_EVENT_REMINDER
from apps.notifications.services import notify


class Command(BaseCommand):
    help = "Отправляет наступившие напоминания о личных событиях."

    def handle(self, *args, **options):
        now = timezone.now()
        due = PersonalEvent.objects.filter(remind_at__lte=now, reminded_at__isnull=True, user__is_active=True)
        for pk in due.values_list("pk", flat=True).iterator():
            with transaction.atomic():
                if not due.filter(pk=pk).update(reminded_at=now):
                    continue
                event = PersonalEvent.objects.select_related("user").get(pk=pk)
                notify([event.user], PERSONAL_EVENT_REMINDER, None, _(
                    "Напоминание: %(title)s, %(when)s."
                ) % {"title": event.title, "when": timezone.localtime(event.starts_at).strftime("%d.%m.%Y %H:%M")},
                    mail=True, personal_event=event)
