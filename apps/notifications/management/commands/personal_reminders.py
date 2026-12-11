from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Exists, F, OuterRef
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.calendar_app.models import PersonalEvent
from apps.notifications.models import PERSONAL_EVENT_REMINDER
from apps.notifications.services import notify


class Command(BaseCommand):
    help = "Отправляет наступившие напоминания о личных событиях."

    def handle(self, *args, **options):
        now = timezone.now()
        active_owner = User.objects.filter(pk=OuterRef("user_id"), is_active=True)
        due = PersonalEvent.objects.filter(Exists(active_owner), remind_at__lte=now, reminded_at__isnull=True)
        for pk, user_id in due.values_list("pk", "user_id").iterator():
            with transaction.atomic():
                claimed = due.filter(pk=pk, user_id=user_id).update(
                    reminded_at=now, updated_at=now, revision=F("revision") + 1,
                )
                if claimed != 1:
                    continue
                event = PersonalEvent.objects.select_related("user").get(pk=pk)
                notify([event.user], PERSONAL_EVENT_REMINDER, None, _(
                    "Напоминание: %(title)s, %(when)s."
                ) % {"title": event.title, "when": timezone.localtime(event.starts_at).strftime("%d.%m.%Y %H:%M")},
                    mail=True, personal_event=event)
