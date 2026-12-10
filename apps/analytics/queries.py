from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Prefetch, Q

from apps.accounts.models import Department
from apps.core.enums import ReportState
from apps.plan.models import Event, EventAssignee
from apps.plan.visibility import assignment_types
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import EventReport

from .metrics import UNASSESSED, ExecutionIndex, Summary, Timeliness


def filtered_events(user, filters):
    events = Event.objects.visible_to(user)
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


def summarize(results, today):
    reports = [result.report for result in results if result.report is not None]
    return Summary(
        len({result.event.pk for result in results}), ExecutionIndex(result.report for result in results),
        Timeliness(reports, today), sum(report.state == ReportState.SUBMITTED for report in reports),
    )


def direction_summaries(results, today):
    groups = defaultdict(list)
    for result in results:
        groups[result.event.direction].append(result)
    return [(direction, summarize(groups[direction], today))
            for direction in sorted(groups, key=lambda item: (item.number, item.pk))]


def department_summaries(results, today, *, department=None):
    groups = defaultdict(list)
    department_type, _ = assignment_types()
    for result in results:
        for assignment in result.event.analytics_assignments:
            if assignment.assignable_type_id == department_type.pk and (
                department is None or assignment.assignable_id == department
            ):
                groups[assignment.assignable_id].append(result)
    departments = Department.objects.in_bulk(groups)
    rows = [(departments[pk], summarize(items, today)) for pk, items in groups.items() if pk in departments]
    return sorted(rows, key=lambda row: (
        -(row[1].execution.index if row[1].execution.index is not None else -1),
        -(row[1].timing.on_time if row[1].timing.on_time is not None else -1),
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
        self.period = filters.get("period") or DeadlineResolver.current_period(self.today)

    def run(self):
        reports = EventReport.objects.filter(event__in=self.events).select_related("reporting_period")
        matching = filtered_reports(reports, self.filters.get("status"))
        current = {report.event_id: report for report in reports.filter(reporting_period=self.period)}
        results = self._current_results(current)
        department = self.filters.get("department")
        return {
            "summary": summarize(results, self.today),
            "directions": direction_summaries(results, self.today),
            "departments": department_summaries(results, self.today, department=getattr(department, "pk", department)),
            "periods": self._timeline(matching),
            "urgent": self._urgent(results),
        }

    def _current_results(self, reports):
        status = self.filters.get("status")
        for_event = []
        for event in with_assignments(self.events):
            report = reports.get(event.pk)
            if report:
                report.event = event
            elif self.filters.get("period"):
                continue
            actual_status = (report.execution_status if report else None) or UNASSESSED
            if not status or actual_status == status:
                for_event.append(EventResult(event, report))
        return for_event

    def _timeline(self, reports):
        if self.filters.get("period"):
            reports = reports.filter(reporting_period=self.period)
        periods = defaultdict(list)
        for report in reports.order_by("reporting_period__starts_on"):
            periods[report.reporting_period].append(report)
        return [(period, ExecutionIndex(items).index) for period, items in periods.items()]

    def _urgent(self, results):
        if self.period and self.period.closed_at:
            return []
        items = []
        for event, report in ((item.event, item.report) for item in results):
            if report and report.state not in {ReportState.DRAFT, ReportState.RETURNED}:
                continue
            deadline = DeadlineResolver.effective_deadline(self.period, report) if self.period else event.deadline
            if deadline <= self.today + timedelta(days=14):
                items.append((event, deadline))
        return sorted(items, key=lambda item: (item[1], item[0].code, item[0].pk))
