from datetime import timedelta

from django.db import connections
from django.db.models import DateField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.reports.models import EventReport
from apps.reports.obligations import outstanding_filter

from .visibility import assignment_types


def annotate_reporting(events, period):
    reports = EventReport.objects.filter(event_id=OuterRef("pk"), reporting_period=period)
    return events.annotate(
        current_status=Subquery(reports.values("execution_status")[:1]),
        report_state=Subquery(reports.values("state")[:1]),
        effective_deadline=Coalesce(
            Subquery(reports.values("deadline_override")[:1]),
            Value(period.submission_deadline if period else None, output_field=DateField()),
            "deadline",
        ),
    )


def event_list(events, form, current_period):
    filters = form.cleaned_data
    if filters.get("q"):
        events = search_events(events, filters["q"])
    for field, lookup in (("direction", "direction"), ("year", "target_year")):
        if filters.get(field):
            events = events.filter(**{lookup: filters[field]})
    if plan_year := filters.get("plan_year"):
        events = events.for_plan_year(plan_year)
    if filters.get("department") or filters.get("executor"):
        department_type, user_type = assignment_types()
        if department := filters.get("department"):
            events = events.match_assignments(Q(assignable_type=department_type, assignable_id=department.pk))
        if executor := filters.get("executor"):
            events = events.match_assignments(
                Q(assignable_type=user_type, assignable_id=executor.pk) | Q(responsible_user=executor),
            )
    selected_period = filters.get("period")
    period = selected_period or current_period
    events = annotate_reporting(events, period)
    if status := filters.get("status"):
        reports = EventReport.objects.filter(reporting_period=period)
        if status == "unassessed":
            events = events.exclude(pk__in=reports.filter(execution_status__isnull=False).values("event_id"))
        else:
            events = events.filter(pk__in=reports.filter(execution_status=status).values("event_id"))
    elif selected_period and not (filters.get("overdue") or filters.get("due_this_week")):
        events = events.filter(report_state__isnull=False)
    today = timezone.localdate()
    deadline_field = "effective_deadline" if period else "deadline"
    if filters.get("overdue"):
        events = (events.none() if period and period.closed_at else
                  events.filter(**{f"{deadline_field}__lt": today}).filter(outstanding_filter("report_state")))
    if filters.get("due_this_week"):
        monday = today - timedelta(days=today.weekday())
        events = events.filter(**{f"{deadline_field}__range": (monday, monday + timedelta(days=6))})
    return events.select_related("direction").order_by(filters.get("sort") or "code", "pk")


def event_audit(event):
    return AuditLog.objects.filter(
        Q(subject_type="event", subject_id=str(event.pk)) | Q(changes__event_id=event.pk),
    ).select_related("user")


def search_events(events, query):
    if connections[events.db].vendor != "sqlite":
        return events.filter(Q(title__icontains=query) | Q(code__icontains=query))
    # SQLite's built-in case-insensitive LIKE only folds ASCII letters.
    query = query.casefold()
    matches = [
        pk for pk, title, code in events.values_list("pk", "title", "code").iterator()
        if query in title.casefold() or query in code.casefold()
    ]
    return events.filter(pk__in=matches)
