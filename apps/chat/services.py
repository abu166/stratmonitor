from functools import partial

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.core.authz import authorize
from apps.core.enums import Role
from apps.core.locking import for_update, lock_event_actor
from apps.core.submissions import claim_submission, remember_result
from apps.core.ratelimit import bucket_key, consume
from apps.notifications.services import notify
from apps.plan.models import Event
from apps.plan.recipients import executor_users

from .models import EventMessage
from .permissions import can_post_message


@transaction.atomic
def post_message(event, author, body, *, token=None):
    event = get_object_or_404(for_update(Event.objects.visible_to(author)), pk=event.pk)
    author = lock_event_actor(author, event)[author.pk]
    authorize(author, partial(can_post_message, event_is_visible=True), event)
    submission = claim_submission(author, token, "chat_message")
    if submission is not None and submission.result_id is not None:
        return get_object_or_404(EventMessage, pk=submission.result_id, event=event, user=author)
    message = EventMessage.objects.create(event=event, user=author, body=body)
    remember_result(submission, message.pk)
    notify_participants(event, author)
    return message


def notify_participants(event, author):
    participants = executor_users(event) | User.objects.filter(is_active=True).filter(
        Q(role__in=[Role.DSK, Role.LEADERSHIP]) | Q(observed_events__event=event),
    )
    text = _("Новое сообщение по мероприятию %(code)s.") % {"code": event.code}
    limit, seconds = settings.STRATMONITOR["rate_limits"]["chat-notification"]
    for user in participants.exclude(pk=author.pk).distinct():
        key = bucket_key("chat-notification", f"{event.pk}:{user.pk}")
        with transaction.atomic():
            if consume(key, 1, limit, seconds) is None:
                notify([user], "NewChatMessage", event, text)


def message_queryset(event):
    return event.messages.select_related("user").order_by("pk")


CHAT_PAGE_SIZE = 50


def message_page(event, *, before=None, size=CHAT_PAGE_SIZE):
    messages = message_queryset(event)
    if before is not None:
        messages = messages.filter(pk__lt=before)
    rows = list(messages.order_by("-pk")[:size + 1])
    older = rows[size - 1].pk if len(rows) > size else None
    return list(reversed(rows[:size])), older
