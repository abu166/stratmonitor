from django.core.exceptions import PermissionDenied
from django.db import connections
from django.db.models import Q
from django.http import Http404


DOMAIN_ORDER = {
    label: index for index, label in enumerate((
        "plan.strategicplan", "plan.direction", "reports.reportingperiod",
        "plan.event", "reports.eventreport", "reports.attachment",
    ))
}


def for_update(queryset, *, delete=False):
    features = connections[queryset.db].features
    return queryset.order_by("pk").select_for_update(
        no_key=not delete and features.has_select_for_no_key_update,
        of=("self",) if features.has_select_for_update_of else (),
    )


def lock_rows(*querysets):
    """Acquire only the required domain locks, in model order and ascending PK order.

    Callers can start at any step if the earlier rows are only being read or referenced.
    """
    ordered = sorted(querysets, key=lambda qs: DOMAIN_ORDER[qs.model._meta.label_lower])
    return {qs.model: {row.pk: row for row in for_update(qs)} for qs in ordered}


def lock_users(actor, *target_ids, roles, include_admins=False, department_id=None, delete=False):
    """Lock users by PK after any domain rows and before department rows."""
    from apps.accounts.models import User
    from apps.core.enums import Role

    selected = Q(pk__in={actor.pk, *target_ids})
    if department_id is not None:
        selected |= Q(department_id=department_id)
    if include_admins:
        selected |= Q(role=Role.ADMIN, is_active=True)
    users = {user.pk: user for user in for_update(User.objects.filter(selected), delete=delete)}
    current = users.get(actor.pk)
    if (current is None or not current.is_active or current.role not in roles
            or current.role != actor.role or current.credential_version != actor.credential_version):
        raise PermissionDenied
    return users


def lock_event_actor(actor, event, *target_ids):
    """Reload the actor and recheck visibility after locking the event scope."""
    from apps.plan.models import Event

    users = lock_users(actor, *target_ids, roles=(actor.role,))
    if not Event.objects.visible_to(users[actor.pk]).filter(pk=event.pk).exists():
        raise Http404
    return users
