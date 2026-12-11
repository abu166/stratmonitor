from datetime import timedelta

from django.db.models import DateField, FilteredRelation, Q, Value
from django.db.models.functions import Coalesce

from apps.accounts.models import Department
from apps.core.system_settings import current_settings
from apps.plan.models import Direction, Event
from apps.plan.visibility import assignment_match, assignment_types
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import EventReport, ReportingPeriod
from apps.reports.obligations import outstanding_filter

from .aggregates import execution_counts, execution_index, ranked_departments, summary, summary_counts, with_timing
from .metrics import UNASSESSED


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


class DashboardQuery:
    def __init__(self, user, filters, *, today=None):
        self.events = filtered_events(user, filters)
        self.filters = filters
        self.today = today or DeadlineResolver.local_date()
        self.current_period = DeadlineResolver.current_period(self.today)
        self.period = filters.get("period") or self.current_period

    def run(self, *, weight=None):
        if weight is None:
            weight = current_settings().partial_weight
        events = self.events.order_by().annotate(period_report=FilteredRelation(
            "reports", condition=Q(reports__reporting_period=self.period),
        ))
        status = self.filters.get("status")
        if status == UNASSESSED:
            events = events.filter(Q(period_report__execution_status__isnull=True) | Q(period_report__execution_status=""))
        elif status:
            events = events.filter(period_report__execution_status=status)

        limit = self.today + timedelta(days=14)
        deadline = Coalesce(
            "period_report__deadline_override",
            Value(self.period.submission_deadline if self.period else None, output_field=DateField()),
        )
        events = events.annotate(report_deadline=deadline)
        eligible = bool(self.period and not self.period.closed_at and
                        min(self.period.starts_on, self.period.submission_opens_on) <= limit)
        obligation = (
            outstanding_filter("period_report__state") & Q(assignment_match(Q(pk__isnull=False)))
            if eligible else Q(pk__in=[])
        )
        counts = summary_counts(prefix="period_report__", overdue=obligation & Q(report_deadline__lt=self.today))
        timed = with_timing(events, prefix="period_report__", effective_deadline=deadline)
        directions = {row["direction_id"]: summary(row, weight)
                      for row in timed.values("direction_id").annotate(**counts)}
        departments = self._departments(timed, counts, weight)
        urgent = events.filter(obligation, report_deadline__lte=limit).only("code", "title").order_by(
            "report_deadline", "code", "pk",
        )[:25]
        return {
            "summary": summary(timed.aggregate(**counts), weight),
            "directions": [(direction, directions[direction.pk])
                           for direction in Direction.objects.filter(pk__in=directions).order_by("number", "pk")],
            "departments": departments,
            "periods": self._timeline(status, weight),
            "urgent": [(event, event.report_deadline) for event in urgent],
        }

    def _departments(self, events, counts, weight):
        department_type, _ = assignment_types()
        conditions = {"assignees__assignable_type": department_type}
        if department := self.filters.get("department"):
            conditions["assignees__assignable_id"] = getattr(department, "pk", department)
        rows = {row["assignees__assignable_id"]: summary(row, weight) for row in events.filter(
            **conditions,
        ).values("assignees__assignable_id").annotate(**counts)}
        return ranked_departments([
            (department, rows[department.pk]) for department in Department.objects.filter(pk__in=rows)
        ])

    def _timeline(self, status, weight):
        reports = filtered_reports(EventReport.objects.filter(event__in=self.events), status)
        if self.period and self.period != self.current_period:
            reports = reports.filter(reporting_period=self.period)
        indices = {row["reporting_period_id"]: execution_index(row, weight).index
                   for row in reports.order_by().values("reporting_period_id").annotate(**execution_counts("execution_status"))}
        return [(period, indices[period.pk])
                for period in ReportingPeriod.objects.filter(pk__in=indices).order_by("starts_on")]
