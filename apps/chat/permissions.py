from apps.core.authz import has_role
from apps.core.enums import Role
from apps.plan.models import Event
from apps.plan.permissions import executor_assignments


def can_read_chat(user, event):
    events = Event.objects.visible_to(user).filter(pk=event.pk)
    if has_role(user, Role.DSK, Role.LEADERSHIP):
        return events.exists()
    return events.match_assignments(executor_assignments(user), observer=user).exists()


def can_view_message(user, message):
    return can_read_chat(user, message.event)


def can_post_message(user, event):
    return can_read_chat(user, event) and not has_role(user, Role.ADMIN)
