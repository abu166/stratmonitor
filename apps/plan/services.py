from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from apps.accounts.models import Department
from apps.audit.services import AuditLogger, changes_between, snapshot
from apps.core.authz import authorize
from apps.core.enums import AuditAction
from apps.core.locking import for_update, lock_event_actor
from apps.notifications.services import notify

from .forms import EventForm
from .models import Event, EventAssignee, EventObserver
from .permissions import can_manage_event
from .recipients import executor_users
from .visibility import assignment_types


def assignment_initial(event):
    department_type, _ = assignment_types()
    return [{
        "department" if row.assignable_type_id == department_type.pk else "official": row.assignable_id,
        "responsible_user": row.responsible_user_id, "is_lead": row.is_lead,
    } for row in event.assignees.order_by("-is_lead", "pk")] if event else []


def assignment_snapshot(event):
    return list(event.assignees.order_by("assignable_type_id", "assignable_id").values(
        "assignable_type_id", "assignable_id", "responsible_user_id", "is_lead",
    ))


def save_event(request, form, assignments, before):
    event = form.save(commit=False)
    changed_deadline = persist_event(request, event, before)
    save_assignments(request, event, assignments)
    save_observers(request, event, form.cleaned_data["observers"])
    if changed_deadline:
        notify_deadline(event)
    return event


def persist_event(request, event, before, *, fields=EventForm.Meta.fields):
    creating = event.pk is None
    if creating:
        event.created_by = request.user
    event.save(update_fields=None if creating else [*fields, "updated_at"])
    changes = changes_between(before, snapshot(event, EventForm.Meta.fields))
    if creating or changes:
        AuditLogger.record(AuditAction.CREATE if creating else AuditAction.UPDATE, event, request=request, changes=changes)
    if not creating and "deadline" in changes:
        AuditLogger.record(AuditAction.DEADLINE_CHANGED, event, request=request, changes={"deadline": changes["deadline"]})
    return not creating and "deadline" in changes


def notify_deadline(event):
    notify(executor_users(event), "DeadlineChanged", event,
           _("Изменён срок мероприятия %(code)s.") % {"code": event.code}, mail=True)


def assignment_user_ids(assignments):
    return {row[key].pk for row in assignments for key in ("official", "responsible_user") if row[key]}


@transaction.atomic
def save_assignments(request, event, assignments):
    event = get_object_or_404(for_update(Event.objects.visible_to(request.user)), pk=event.pk)
    assignments = list(assignments)
    user_ids = assignment_user_ids(assignments)
    users = lock_event_actor(request.user, event, *user_ids)
    authorize(users[request.user.pk], can_manage_event, event)
    if sum(bool(row["is_lead"]) for row in assignments) != 1:
        raise ValidationError(_("Укажите ровно одного главного исполнителя."))
    previous = assignment_snapshot(event)
    department_type, user_type = assignment_types()
    department_ids = {row["department"].pk for row in assignments if row["department"]}
    targets = {(bool(row["department"]), (row["department"] or row["official"]).pk) for row in assignments
               if bool(row["department"]) != bool(row["official"])}
    if len(targets) != len(assignments):
        raise ValidationError(_("Укажите разных исполнителей: департамент или должностное лицо."))
    departments = {dept.pk: dept for dept in for_update(Department.objects.filter(pk__in=department_ids))}
    if departments.keys() != department_ids or not user_ids <= users.keys():
        raise ValidationError(_("Список пользователей или департаментов изменился. Обновите страницу."))
    existing = {(row.assignable_type_id, row.assignable_id): row for row in event.assignees.all()}
    event.assignees.filter(is_lead=True).update(is_lead=False)
    for data in assignments:
        target = data["department"] or data["official"]
        target_type = department_type if data["department"] else user_type
        target = (departments if data["department"] else users)[target.pk]
        row = existing.pop((target_type.pk, target.pk), None) or EventAssignee(event=event)
        row.assignable = target
        responsible = data["responsible_user"]
        row.responsible_user = users[responsible.pk] if responsible else None
        row.is_lead = data["is_lead"]
        row.save(update_fields=["responsible_user", "is_lead"] if row.pk else None)
    event.assignees.filter(pk__in=[row.pk for row in existing.values()]).delete()
    event.save(update_fields=["updated_at"])
    audit_assignments(request, event, previous)


def audit_assignments(request, event, previous):
    current = assignment_snapshot(event)
    if previous != current:
        old_users = set(executor_users(event, assignments=previous).values_list("pk", flat=True))
        new_users = executor_users(event, assignments=current).exclude(pk__in=old_users)
        notify(new_users, "AssignedToEvent", event,
               _("Вам назначено мероприятие %(code)s: %(title)s.") % {"code": event.code, "title": event.title}, mail=True)
        AuditLogger.record(AuditAction.ASSIGNEES_CHANGED, event, request=request, changes={
            "assignments": {"before": previous, "after": current},
        })


@transaction.atomic
def save_observers(request, event, observers):
    event = get_object_or_404(for_update(Event.objects.visible_to(request.user)), pk=event.pk)
    current = {user.pk for user in observers}
    users = lock_event_actor(request.user, event, *current)
    authorize(users[request.user.pk], can_manage_event, event)
    if not current <= users.keys():
        raise ValidationError(_("Список пользователей изменился. Обновите страницу."))
    previous = set(event.observers.values_list("user_id", flat=True))
    if current == previous:
        return
    event.observers.filter(user_id__in=previous - current).delete()
    EventObserver.objects.bulk_create([
        EventObserver(event=event, user_id=user_id, added_by=request.user)
        for user_id in current - previous
    ])
    event.save(update_fields=["updated_at"])
    AuditLogger.record(AuditAction.OBSERVERS_CHANGED, event, request=request, changes={
        "observers": {"before": sorted(previous), "after": sorted(current)},
    })
