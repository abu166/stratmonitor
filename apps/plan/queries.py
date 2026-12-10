from datetime import timedelta

from django.db import connections
from django.db.models import DateField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.audit.models import AuditLog
from apps.core.enums import ReportState
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import EventReport

from .models import Event
from .permissions import executor_assignments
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
    if filters.get("department") or filters.get("executor"):
        department_type, user_type = assignment_types()
        if department := filters.get("department"):
            events = events.match_assignments(Q(assignable_type=department_type, assignable_id=department.pk))
        if executor := filters.get("executor"):
            events = events.match_assignments(
                Q(assignable_type=user_type, assignable_id=executor.pk) | Q(responsible_user=executor),
            )
    selected_period = filters.get("period")
    events = annotate_reporting(events, selected_period or current_period)
    if selected_period:
        events = events.filter(report_state__isnull=False)
    if status := filters.get("status"):
        if status == "unassessed":
            events = events.filter(Q(current_status__isnull=True) | Q(current_status=""))
        else:
            events = events.filter(current_status=status)
    today = timezone.localdate()
    if filters.get("overdue"):
        events = events.filter(deadline__lt=today).filter(
            Q(report_state__isnull=True) | Q(report_state__in=[ReportState.DRAFT, ReportState.RETURNED]),
        )
    if filters.get("due_this_week"):
        monday = today - timedelta(days=today.weekday())
        events = events.filter(deadline__range=(monday, monday + timedelta(days=6)))
    return events.select_related("direction").order_by(filters.get("sort") or "code", "pk")


def task_groups(user):
    period = DeadlineResolver.current_period()
    events = Event.objects.visible_to(user).match_assignments(executor_assignments(user))
    events = annotate_reporting(events, period).select_related("direction").order_by("effective_deadline", "code", "pk")
    action, review, complete = [], [], []
    for event in events:
        if event.report_state == ReportState.SUBMITTED:
            review.append(event)
        elif event.report_state == ReportState.ACCEPTED or (period and period.closed_at):
            complete.append(event)
        else:
            action.append(event)
    return [(_("Требует действия"), action), (_("На проверке"), review), (_("Завершено"), complete)]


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
