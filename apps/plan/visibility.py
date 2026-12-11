from django.contrib.contenttypes.models import ContentType
from django.db import models, transaction
from django.db.models import Exists, F, OuterRef, Q

from apps.core.enums import Role


def assignment_types():
    from apps.accounts.models import Department, User

    types = ContentType.objects.get_for_models(Department, User)
    return types[Department], types[User]


def assignment_match(conditions, *, observer=None):
    from .models import EventAssignee, EventObserver

    match = Exists(EventAssignee.objects.filter(conditions, event_id=OuterRef("pk")))
    if observer is not None:
        match |= Exists(EventObserver.objects.filter(user=observer, event_id=OuterRef("pk")))
    return match


class EventQuerySet(models.QuerySet):
    def visible_to(self, user):
        if not user.is_authenticated or not user.is_active:
            return self.none()
        events = self.filter(deleted_at__isnull=True)
        if user.role in {Role.DSK, Role.LEADERSHIP, Role.ADMIN}:
            return events
        department_type, user_type = assignment_types()
        assignments = Q(assignable_type=user_type, assignable_id=user.pk)
        if user.department_id is not None:
            assignments |= Q(assignable_type=department_type, assignable_id=user.department_id)
        return events.match_assignments(assignments, observer=user)

    def for_plan_year(self, year):
        return self.filter(strategic_plan__year_from__lte=year, strategic_plan__year_to__gte=year)

    def match_assignments(self, conditions, *, observer=None):
        return self.filter(assignment_match(conditions, observer=observer))

    def update(self, **kwargs):
        if {"direction", "direction_id", "strategic_plan", "strategic_plan_id", "deleted_at", "archived_code", "code"} & kwargs.keys():
            raise ValueError("Use Event.save() to change the direction, archive state or code.")
        kwargs.setdefault("revision", F("revision") + 1)
        return super().update(**kwargs)

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        if kwargs.get("update_conflicts") and {
            "direction", "direction_id", "strategic_plan", "strategic_plan_id", "deleted_at", "archived_code", "code",
        }.intersection(kwargs.get("update_fields") or ()):
            raise ValueError("Use Event.save() to change the direction, archive state or code.")
        from .models import lock_directions, validate_live_code

        with transaction.atomic(using=self.db):
            directions = lock_directions({event.direction_id for event in objs}, using=self.db)
            for event in objs:
                event.strategic_plan_id = directions[event.direction_id].strategic_plan_id
                if event.deleted_at is not None:
                    event.archive_code(self.db, event.code)
                else:
                    validate_live_code(event.code)
            return super().bulk_create(objs, **kwargs)
