from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from django.db.models import Prefetch

from apps.accounts.models import Department
from apps.analytics.metrics import UNASSESSED, ExecutionIndex, Summary, Timeliness
from apps.analytics.queries import DashboardQuery, filtered_events, filtered_reports
from apps.analytics.reporting import reporting_summaries
from apps.core.enums import ExecutionStatus, Half, ReportState, Role
from apps.core.tests.factories import (
    make_assignee, make_department, make_direction, make_event, make_period, make_report, make_user,
)

from apps.core.system_settings import current_settings
from apps.plan.models import Event, EventAssignee
from apps.plan.visibility import assignment_types
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import EventReport
from apps.reports.obligations import outstanding_obligations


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
        len({result.event.pk for result in results}), ExecutionIndex(reports, weight=weight),
        Timeliness(reports, today, overdue=overdue),
        sum(report.state == ReportState.SUBMITTED for report in reports),
        len(reports),
        sum(result.report is None and result.obligation_deadline is not None for result in results),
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


class LegacyDashboardQuery:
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
            "urgent": [(event, deadline, self.period) for event, deadline in self._urgent(results)],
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


def comparable(data):
    def stats(value):
        return (value.table_values(), value.reviewing, value.execution.ratio, value.timing.on_time_ratio)

    return {
        "summary": stats(data["summary"]),
        "directions": [(item.pk, stats(value)) for item, value in data["directions"]],
        "departments": [(item.pk, stats(value)) for item, value in data["departments"]],
        "periods": [(item.pk, index) for item, index in data["periods"]],
        "urgent": [(item.pk, deadline) for item, deadline, _ in data["urgent"][:25]],
    }


class DashboardAggregateParityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.today = date(2026, 9, 27)
        cls.current = make_period()
        cls.earlier = make_period(year=2025, half=Half.SECOND, closed_at=timezone.now())
        cls.user = make_user(role=Role.DSK)
        cls.unit, second = make_department(), make_department()
        direction = make_direction()
        other = make_direction(strategic_plan=direction.strategic_plan, number=2)
        for index in range(34):
            event = make_event(direction=other if index % 3 else direction, created_by=cls.user)
            if index != 33:
                make_assignee(event, cls.unit)
            if index % 2:
                make_assignee(event, second)
            if index % 4:
                submitted = timezone.make_aware(datetime(2026, 9, 29, 23, 45)) + timedelta(days=index % 3)
                make_report(
                    event, cls.current, state=ReportState.SUBMITTED if index % 2 else ReportState.RETURNED,
                    execution_status=[None, *ExecutionStatus.values][index % 5],
                    submitted_at=submitted if index % 3 else None,
                    submitted_deadline=date(2026, 9, 30) if index % 5 else None,
                    submitted_late=(index % 2 == 0) if index % 4 == 1 else None,
                    deadline_override=cls.today + timedelta(days=index % 7 - 3),
                )
            if index % 2:
                make_report(event, cls.earlier, execution_status=ExecutionStatus.PARTIAL)

    def test_sql_aggregates_match_legacy_calculator(self):
        for filters in ({}, {"period": self.earlier}, {"status": UNASSESSED}, {"department": self.unit},
                        {"department": self.unit, "status": ExecutionStatus.PARTIAL}):
            with self.subTest(filters=filters):
                weight = Decimal("0.37")
                legacy = LegacyDashboardQuery(self.user, filters, today=self.today).run(weight=weight)
                actual = DashboardQuery(self.user, filters, today=self.today).run(weight=weight)
                self.assertEqual(comparable(actual), comparable(legacy))

    def test_inclusive_deadline_and_legacy_submission_timing(self):
        deadline = self.current.submission_deadline
        last_minute = datetime(2026, 9, 30, 18, 59, tzinfo=UTC)
        next_day = datetime(2026, 9, 30, 19, tzinfo=UTC)
        cases = (
            (last_minute, deadline, True, deadline - timedelta(days=2), (0, False)),
            (next_day, deadline, False, deadline + timedelta(days=2), (1, True)),
            (next_day, None, False, None, (None, False)),
            (last_minute, None, True, None, (None, True)),
            (next_day, None, None, deadline + timedelta(days=1), (0, False)),
            (next_day, None, None, deadline - timedelta(days=1), (2, True)),
        )
        direction = make_direction()
        reports = []
        for submitted, snapshot, legacy_late, override, expected in cases:
            report = make_report(
                make_event(direction=direction, created_by=self.user), self.current, state=ReportState.SUBMITTED,
                submitted_at=submitted, submitted_deadline=snapshot, submitted_late=legacy_late,
                deadline_override=override,
            )
            timing = DeadlineResolver.submission_timing(report)
            self.assertEqual((timing.delay, timing.late), expected)
            reports.append(report)
        summary, _, _ = reporting_summaries(
            Event.objects.visible_to(self.user).filter(direction=direction), [self.current],
            filters={}, today=deadline, weight=Decimal("0.5"),
        )
        python_timing = Timeliness(reports, deadline)
        self.assertEqual((python_timing.on_time, python_timing.average_delay), (Decimal("50.0"), 1.5))
        self.assertEqual(
            (summary.timing.on_time, summary.timing.average_delay), (python_timing.on_time, python_timing.average_delay),
        )
