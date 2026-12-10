from django.contrib.contenttypes.models import ContentType
from django.db import models, transaction
from django.db.models import Exists, OuterRef, Q

from apps.core.enums import Role


def assignment_types():
    from apps.accounts.models import Department, User

    types = ContentType.objects.get_for_models(Department, User)
    return types[Department], types[User]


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
        from .models import EventAssignee, EventObserver

        match = Exists(EventAssignee.objects.filter(conditions, event_id=OuterRef("pk")))
        if observer is not None:
            match |= Exists(EventObserver.objects.filter(user=observer, event_id=OuterRef("pk")))
        return self.filter(match)

    def update(self, **kwargs):
        if {"direction", "direction_id", "strategic_plan", "strategic_plan_id"} & kwargs.keys():
            raise ValueError("Use Event.save() to change the direction.")
        return super().update(**kwargs)

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        if kwargs.get("update_conflicts") and {
            "direction", "direction_id", "strategic_plan", "strategic_plan_id",
        }.intersection(kwargs.get("update_fields") or ()):
            raise ValueError("Use Event.save() to change the direction.")
        with transaction.atomic(using=self.db):
            for event in sorted(objs, key=lambda item: item.direction_id):
                event.derive_plan(using=self.db, lock=True)
            return super().bulk_create(objs, **kwargs)
