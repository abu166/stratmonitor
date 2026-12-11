from django.db.models import Count, F, Q

from apps.core.enums import ReportState
from apps.plan.models import Event
from apps.plan.visibility import assignment_types

from .models import EventReport


def review_queue(user, filters):
    visible = Event.objects.visible_to(user)
    if direction := filters.get("direction"):
        visible = visible.filter(direction=direction)
    if department := filters.get("department"):
        department_type, _ = assignment_types()
        visible = visible.match_assignments(Q(assignable_type=department_type, assignable_id=department.pk))
    queue = EventReport.objects.filter(event__in=visible, state=ReportState.SUBMITTED)
    if period := filters.get("period"):
        queue = queue.filter(reporting_period=period)
    return queue.select_related("event__direction", "reporting_period", "submitted_by").annotate(
        file_count=Count("attachments", filter=Q(attachments__deleted_at__isnull=True)),
    ).order_by(F("submitted_at").asc(nulls_last=True), "pk")
