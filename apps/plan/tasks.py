from dataclasses import dataclass
from datetime import date

from django.db.models import F, Value
from django.db.models.functions import Coalesce
from django.utils.translation import gettext_lazy as _

from apps.core.enums import ReportState
from apps.core.pagination import paginate
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import EventReport, ReportingPeriod
from apps.reports.obligations import applicable_periods, assigned_events, outstanding_filter

from .models import Event
from .queries import annotate_reporting

FIELDS = ("task_event", "task_period", "report_state", "effective_deadline", "event_code", "period_start")
ORDER = ("effective_deadline", "event_code", "period_start", "task_event")


@dataclass(frozen=True)
class Task:
    event: Event
    period: ReportingPeriod
    state: str | None
    deadline: date


def action_rows(events):
    queries = [
        annotate_reporting(events, period).filter(outstanding_filter("report_state")).order_by().values(
            *FIELDS[2:4], task_event=F("pk"), task_period=Value(period.pk),
            event_code=F("code"), period_start=Value(period.starts_on),
        ).values(*FIELDS)
        for period in applicable_periods(DeadlineResolver.local_date())
    ]
    if not queries:
        return []
    return queries[0].union(*queries[1:], all=True).order_by(*ORDER)


def reviewed_rows(events, state):
    return EventReport.objects.filter(event__in=events, state=state).annotate(
        task_event=F("event_id"), task_period=F("reporting_period_id"), report_state=F("state"),
        effective_deadline=Coalesce("deadline_override", "reporting_period__submission_deadline"),
        event_code=F("event__code"), period_start=F("reporting_period__starts_on"),
    ).values(*FIELDS).order_by(*ORDER)


def task_groups(request):
    events = assigned_events(user=request.user)
    groups = []
    for key, label, rows in (
        ("action_page", _("Требует действия"), action_rows(events)),
        ("review_page", _("На проверке"), reviewed_rows(events, ReportState.SUBMITTED)),
        ("complete_page", _("Завершено"), reviewed_rows(events, ReportState.ACCEPTED)),
    ):
        page = paginate(request, rows, parameter=key)
        groups.append({"key": key, "label": label, "page": page, "rows": list(page)})

    event_ids = {row["task_event"] for group in groups for row in group["rows"]}
    period_ids = {row["task_period"] for group in groups for row in group["rows"]}
    task_events = events.select_related("direction").in_bulk(event_ids)
    periods = ReportingPeriod.objects.in_bulk(period_ids)
    for group in groups:
        page, key = group["page"], group["key"]
        page.object_list = [
            Task(task_events[row["task_event"]], periods[row["task_period"]],
                 row["report_state"], row["effective_deadline"])
            for row in group.pop("rows") if row["task_event"] in task_events and row["task_period"] in periods
        ]
        if page.has_previous():
            page.previous_query = page_query(request, key, page.previous_page_number())
        if page.has_next():
            page.next_query = page_query(request, key, page.next_page_number())
    return [(group["label"], group["page"]) for group in groups]


def page_query(request, key, number):
    query = request.GET.copy()
    query[key] = number
    return query
