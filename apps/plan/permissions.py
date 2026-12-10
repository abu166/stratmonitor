from django.db.models import Q

from apps.core.authz import has_role
from apps.core.enums import Role

from .models import Event
from .visibility import assignment_types


def can_view_event(user, event):
    return Event.objects.visible_to(user).filter(pk=event.pk).exists()


def can_manage_event(user, obj=None):
    return has_role(user, Role.DSK)


def can_manage_plan(user, obj=None):
    return has_role(user, Role.DSK)


def can_manage_direction(user, obj=None):
    return has_role(user, Role.DSK)


def executor_assignments(user):
    department_type, user_type = assignment_types()
    if user.role == Role.OFFICIAL:
        return Q(assignable_type=user_type, assignable_id=user.pk)
    if user.department_id and user.role in {Role.DEPT_HEAD, Role.STAFF}:
        conditions = Q(assignable_type=department_type, assignable_id=user.department_id)
        if user.role == Role.STAFF:
            conditions &= Q(responsible_user=user)
        return conditions
    return Q(pk__in=[])


def can_assign_responsible(user, assignment, *, event_is_visible=False):
    if not event_is_visible and not can_view_event(user, assignment.event):
        return False
    department_type, _ = assignment_types()
    return assignment.assignable_type_id == department_type.pk and (
        has_role(user, Role.DSK)
        or (has_role(user, Role.DEPT_HEAD) and assignment.assignable_id == user.department_id)
    )
