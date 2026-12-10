from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import Prefetch, Q

from apps.accounts.models import Department
from apps.core.enums import ReportState
from apps.core.system_settings import current_settings
from apps.plan.models import Event, EventAssignee
from apps.plan.visibility import assignment_types
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import EventReport
from apps.reports.obligations import outstanding_obligations

from .metrics import UNASSESSED, ExecutionIndex, Summary, Timeliness


def filtered_events(user, filters):
    events = Event.objects.visible_to(user)
    if plan_year := filters.get("plan_year"):
        events = events.for_plan_year(plan_year)
    for key, lookup in (("year", "target_year"), ("direction", "direction")):
        if filters.get(key):
            events = events.filter(**{lookup: filters[key]})
    if department := filters.get("department"):
        department_type, _ = assignment_types()
        events = events.match_assignments(Q(
            assignable_type=department_type, assignable_id=getattr(department, "pk", department),
        ))
    return events


def filtered_reports(reports, status):
    if status == UNASSESSED:
        return reports.filter(Q(execution_status__isnull=True) | Q(execution_status=""))
    return reports.filter(execution_status=status) if status else reports


@dataclass(frozen=True)
class EventResult:
    event: Event
    report: EventReport | None
    obligation_deadline: date | None = None


def summarize(results, today, *, use_obligations=False, weight=None):
    reports = [result.report for result in results if result.report is not None]
    overdue = sum(
        result.obligation_deadline is not None and result.obligation_deadline < today for result in results
    ) if use_obligations else None
    return Summary(
        len({result.event.pk for result in results}), ExecutionIndex((result.report for result in results), weight=weight),
        Timeliness(reports, today, overdue=overdue),
        sum(report.state == ReportState.SUBMITTED for report in reports),
    )


def direction_summaries(results, today, *, use_obligations=False, weight=None):
    groups = defaultdict(list)
    for result in results:
        groups[result.event.direction].append(result)
    return [(direction, summarize(groups[direction], today, use_obligations=use_obligations, weight=weight))
            for direction in sorted(groups, key=lambda item: (item.number, item.pk))]


def department_summaries(results, today, *, department=None, use_obligations=False, weight=None):
    groups = defaultdict(list)
    department_type, _ = assignment_types()
    for result in results:
        for assignment in result.event.analytics_assignments:
            if assignment.assignable_type_id == department_type.pk and (
                department is None or assignment.assignable_id == department
            ):
                groups[assignment.assignable_id].append(result)
    departments = Department.objects.in_bulk(groups)
    rows = [
        (departments[pk], summarize(items, today, use_obligations=use_obligations, weight=weight))
        for pk, items in groups.items() if pk in departments
    ]
    return sorted(rows, key=lambda row: (
        -(row[1].execution.ratio if row[1].execution.ratio is not None else -1),
        -(row[1].timing.on_time_ratio if row[1].timing.on_time_ratio is not None else -1),
        row[0].short_name.casefold(), row[0].pk,
    ))


def with_assignments(events, assignments=None):
    if assignments is None:
        assignments = EventAssignee.objects.order_by("-is_lead", "pk")
    return events.select_related("direction", "strategic_plan").prefetch_related(
        Prefetch("assignees", queryset=assignments, to_attr="analytics_assignments"),
    )


class DashboardQuery:
    def __init__(self, user, filters, *, today=None):
        self.events = filtered_events(user, filters)
        self.filters = filters
        self.today = today or DeadlineResolver.local_date()
        self.current_period = DeadlineResolver.current_period(self.today)
        self.period = filters.get("period") or self.current_period

    def run(self, *, weight=None):
        reports = EventReport.objects.filter(event__in=self.events).select_related("reporting_period")
        matching = filtered_reports(reports, self.filters.get("status"))
        current = {report.event_id: report for report in reports.filter(reporting_period=self.period)}
        obligations = {
            item.event.pk: item.deadline for item in outstanding_obligations(
                events=self.events, period=self.period, through=self.today + timedelta(days=14),
            )
        } if self.period else {}
        results = self._current_results(current, obligations)
        department = self.filters.get("department")
        if weight is None:
            weight = current_settings().partial_weight
        return {
            "summary": summarize(results, self.today, use_obligations=True, weight=weight),
            "directions": direction_summaries(results, self.today, use_obligations=True, weight=weight),
            "departments": department_summaries(results, self.today, department=getattr(department, "pk", department),
                                               use_obligations=True, weight=weight),
            "periods": self._timeline(matching, weight),
            "urgent": self._urgent(results),
        }

    def _current_results(self, reports, obligations):
        status = self.filters.get("status")
        for_event = []
        for event in with_assignments(self.events):
            report = reports.get(event.pk)
            if report:
                report.event = event
            actual_status = (report.execution_status if report else None) or UNASSESSED
            if not status or actual_status == status:
                for_event.append(EventResult(event, report, obligations.get(event.pk)))
        return for_event

    def _timeline(self, reports, weight):
        if self.period and self.period != self.current_period:
            reports = reports.filter(reporting_period=self.period)
        periods = defaultdict(list)
        for report in reports.order_by("reporting_period__starts_on"):
            periods[report.reporting_period].append(report)
        return [(period, ExecutionIndex(items, weight=weight).index) for period, items in periods.items()]

    def _urgent(self, results):
        limit = self.today + timedelta(days=14)
        return sorted(
            ((item.event, item.obligation_deadline) for item in results
             if item.obligation_deadline is not None and item.obligation_deadline <= limit),
            key=lambda item: (item[1], item[0].code, item[0].pk),
        )
