from hashlib import sha256

from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.core.authz import authorize
from apps.core.enums import Role
from apps.core.ratelimit import bucket_lock
from apps.notifications.services import notify
from apps.plan.models import Event
from apps.plan.recipients import executor_users

from .models import EventMessage
from .permissions import can_post_message


@transaction.atomic
def post_message(event, author, body):
    event = Event.objects.select_for_update().get(pk=event.pk)
    authorize(author, can_post_message, event)
    message = EventMessage.objects.create(event=event, user=author, body=body)
    transaction.on_commit(lambda: notify_participants(event, author))
    return message


def notify_participants(event, author):
    participants = executor_users(event) | User.objects.filter(is_active=True).filter(
        Q(role__in=[Role.DSK, Role.LEADERSHIP]) | Q(observed_events__event=event),
    )
    text = _("Новое сообщение по мероприятию %(code)s.") % {"code": event.code}
    for user in participants.exclude(pk=author.pk).distinct():
        key = f"chat-notification:{event.pk}:{user.pk}"
        bucket = sha256(key.encode()).digest()[0] % 64
        with bucket_lock(bucket):
            if not cache.get(key):
                notify([user], "NewChatMessage", event, text)
                cache.set(key, True, timeout=600)


def message_queryset(event):
    return event.messages.select_related("user").order_by("pk")


def message_page(event, *, before=None, size=50):
    messages = message_queryset(event)
    if before is not None:
        messages = messages.filter(pk__lt=before)
    rows = list(messages.order_by("-pk")[:size + 1])
    older = rows[size - 1].pk if len(rows) > size else None
    return list(reversed(rows[:size])), older
