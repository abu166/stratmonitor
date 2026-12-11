from datetime import timedelta

from django.db.models import OuterRef, Q, Subquery
from django.utils import timezone

from apps.audit.models import EventAuditLink
from apps.core.search import FoldedText
from apps.reports.models import EventReport
from apps.reports.obligations import UNASSESSED, period_deadline_expression, reporting_rows, unassessed_filter

from .visibility import assignment_types


def annotate_reporting(events, period):
    reports = EventReport.objects.filter(event_id=OuterRef("pk"), reporting_period=period)
    return events.annotate(
        current_status=Subquery(reports.values("execution_status")[:1]),
        report_state=Subquery(reports.values("state")[:1]),
        effective_deadline=period_deadline_expression(
            period, Subquery(reports.values("deadline_override")[:1]), "deadline",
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
        if status == UNASSESSED:
            events = events.exclude(pk__in=reports.exclude(unassessed_filter("execution_status")).values("event_id"))
            if filters.get("saved_unassessed"):
                events = events.filter(report_state__isnull=False)
        else:
            events = events.filter(pk__in=reports.filter(execution_status=status).values("event_id"))
    elif selected_period and not (filters.get("dashboard_scope") or filters.get("overdue") or filters.get("due_this_week")):
        events = events.filter(report_state__isnull=False)
    today = timezone.localdate()
    deadline_field = "effective_deadline" if period else "deadline"
    if filters.get("overdue"):
        if period:
            rows, _, obligation = reporting_rows(events, period, status=None, through=today)
            events = rows.filter(obligation, report_deadline__lt=today)
        else:
            events = events.filter(deadline__lt=today)
    if filters.get("due_this_week"):
        monday = today - timedelta(days=today.weekday())
        events = events.filter(**{f"{deadline_field}__range": (monday, monday + timedelta(days=6))})
    return events.select_related("direction").order_by(filters.get("sort") or "code", "pk")


def event_audit(event):
    return EventAuditLink.objects.filter(event=event).select_related("audit__user").defer(
        "audit__ip", "audit__user_agent",
    )


def search_events(events, query):
    query = query.casefold()
    return events.alias(folded_title=FoldedText("title"), folded_code=FoldedText("code")).filter(
        Q(folded_title__contains=query) | Q(folded_code__contains=query),
    )
