from apps.core.authz import has_role
from apps.core.enums import Role
from apps.plan.models import Event
from apps.plan.permissions import executor_assignments


def can_read_chat(user, event, *, event_is_visible=False):
    if not user.is_authenticated or not user.is_active:
        return False
    if has_role(user, Role.DSK, Role.LEADERSHIP) and event_is_visible:
        return True
    events = Event.objects.all() if event_is_visible else Event.objects.visible_to(user)
    events = events.filter(pk=event.pk)
    if has_role(user, Role.DSK, Role.LEADERSHIP):
        return events.exists()
    return events.match_assignments(executor_assignments(user), observer=user).exists()


def can_view_message(user, message):
    return can_read_chat(user, message.event)


def can_post_message(user, event, *, chat_is_readable=False):
    return not has_role(user, Role.ADMIN) and (chat_is_readable or can_read_chat(user, event))
