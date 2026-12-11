from django.db.models import Value

from apps.core.authz import has_role
from apps.core.enums import Role
from apps.plan.models import Event
from apps.plan.permissions import executor_assignments
from apps.plan.visibility import assignment_match


def with_chat_access(events, user):
    participant = Value(True) if has_role(user, Role.DSK, Role.LEADERSHIP) else assignment_match(
        executor_assignments(user), observer=user,
    )
    return events.annotate(chat_participant=participant)


def can_read_chat(user, event, *, event_is_visible=False):
    if not user.is_authenticated or not user.is_active:
        return False
    if event_is_visible and hasattr(event, "chat_participant"):
        return event.chat_participant
    if event_is_visible and has_role(user, Role.DSK, Role.LEADERSHIP):
        return True
    return with_chat_access(Event.objects.visible_to(user), user).filter(pk=event.pk, chat_participant=True).exists()


def can_view_message(user, message):
    return can_read_chat(user, message.event)


def can_post_message(user, event, *, chat_is_readable=False, event_is_visible=False):
    return not has_role(user, Role.ADMIN) and (chat_is_readable or can_read_chat(user, event, event_is_visible=event_is_visible))
