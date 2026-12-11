from datetime import timedelta
from heapq import nsmallest

from django.db.models import Q

from apps.core.system_settings import current_settings
from apps.plan.models import Event
from apps.plan.visibility import assignment_types
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import EventReport, ReportingPeriod
from apps.reports.obligations import applicable_periods, reporting_rows, unassessed_filter

from .aggregates import execution_counts, execution_index
from .metrics import UNASSESSED
from .reporting import reporting_summaries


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
        return reports.filter(unassessed_filter("execution_status"))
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
        total, directions, departments = reporting_summaries(
            self.events, [self.period], filters=self.filters, today=self.today, weight=weight,
        )
        status = self.filters.get("status")
        return {
            "summary": total,
            "directions": directions,
            "departments": departments,
            "periods": self._timeline(status, weight),
            "urgent": self._urgent(status),
        }

    def _urgent(self, status):
        limit = self.today + timedelta(days=14)
        periods = applicable_periods(limit)
        if self.filters.get("period"):
            periods = periods.filter(pk=self.period.pk)

        def candidates():
            for period in periods:
                rows, _, obligation = reporting_rows(self.events, period, status=status, through=limit)
                soon = rows.filter(obligation, report_deadline__lte=limit).only("code", "title").order_by(
                    "report_deadline", "code", "pk",
                )[:25]
                for event in soon:
                    yield event, event.report_deadline, period

        return nsmallest(25, candidates(), key=lambda item: (item[1], item[0].code, item[0].pk, item[2].starts_on))

    def _timeline(self, status, weight):
        reports = filtered_reports(EventReport.objects.filter(event__in=self.events), status)
        if self.period and self.period != self.current_period:
            reports = reports.filter(reporting_period=self.period)
        indices = {row["reporting_period_id"]: execution_index(row, weight).index
                   for row in reports.order_by().values("reporting_period_id").annotate(**execution_counts("execution_status"))}
        return [(period, indices[period.pk])
                for period in ReportingPeriod.objects.filter(pk__in=indices).order_by("starts_on")]
