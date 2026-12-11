from dataclasses import dataclass

from django.db.models import DateField, FilteredRelation, Q, Value
from django.db.models.functions import Coalesce

from apps.core.enums import ReportState
from apps.plan.models import Event
from apps.plan.permissions import executor_assignments
from apps.plan.visibility import assignment_match

from .deadlines import DeadlineResolver
from .models import EventReport, ReportingPeriod

UNASSESSED = "unassessed"
OUTSTANDING_STATES = (ReportState.DRAFT, ReportState.RETURNED)


def outstanding_filter(field):
    return Q(**{f"{field}__isnull": True}) | Q(**{f"{field}__in": OUTSTANDING_STATES})


def applicable_periods(through):
    # Drafts apply from the calendar period start, and an early submission window
    # may bring an upcoming period into the reporting horizon.
    return ReportingPeriod.objects.filter(closed_at__isnull=True).filter(
        Q(starts_on__lte=through) | Q(submission_opens_on__lte=through),
    )


def unassessed_filter(field):
    return Q(**{f"{field}__isnull": True}) | Q(**{field: ""})


def effective_deadline_expression(override="deadline_override", default="reporting_period__submission_deadline", *fallbacks):
    return Coalesce(override, default, *fallbacks)


def period_deadline_expression(period, override, *fallbacks):
    default = Value(period.submission_deadline if period else None, output_field=DateField())
    return effective_deadline_expression(override, default, *fallbacks)


def reporting_rows(events, period, *, status, through):
    """One row per visible event for a period, including events without a report."""
    rows = events.order_by().annotate(period_report=FilteredRelation(
        "reports", condition=Q(reports__reporting_period=period),
    ))
    if status == UNASSESSED:
        rows = rows.filter(unassessed_filter("period_report__execution_status"))
    elif status:
        rows = rows.filter(period_report__execution_status=status)

    deadline = period_deadline_expression(period, "period_report__deadline_override")
    obligation = Q(pk__in=[])
    if period and not period.closed_at and min(period.starts_on, period.submission_opens_on) <= through:
        obligation = outstanding_filter("period_report__state") & Q(assignment_match(Q(pk__isnull=False)))
    return rows.annotate(report_deadline=deadline), deadline, obligation


def assigned_events(*, user=None, events=None):
    if user is not None:
        return Event.objects.visible_to(user).match_assignments(executor_assignments(user))
    if events is None:
        events = Event.objects.filter(deleted_at__isnull=True)
    return events.match_assignments(Q(pk__isnull=False))


@dataclass(frozen=True)
class Obligation:
    event: Event
    period: ReportingPeriod
    report: EventReport | None

    @property
    def deadline(self):
        return DeadlineResolver.effective_deadline(self.period, self.report)

    @property
    def state(self):
        return self.report.state if self.report else None


def outstanding_obligations(*, user=None, events=None, period=None, through=None, due_range=None, due_dates=None):
    through = through or DeadlineResolver.local_date()
    periods = applicable_periods(through)
    if period is not None:
        periods = periods.filter(pk=period.pk)
    events = assigned_events(user=user, events=events)
    for period in periods:
        reports = EventReport.objects.filter(event__in=events, reporting_period=period)
        if due_dates is not None:
            matches = period.submission_deadline in due_dates
            overrides = Q(deadline_override__in=due_dates)
        elif due_range is not None:
            matches = due_range[0] <= period.submission_deadline <= due_range[1]
            overrides = Q(deadline_override__range=due_range)
        else:
            matches = True
            overrides = Q(deadline_override__isnull=False)

        outstanding = reports.filter(outstanding_filter("state")).filter(
            overrides | (Q(deadline_override__isnull=True) if matches else Q(pk__in=[])),
        ).select_related("event__direction")
        for report in outstanding:
            yield Obligation(report.event, period, report)
        if matches:
            missing = events.exclude(pk__in=reports.values("event_id")).select_related("direction")
            for event in missing:
                yield Obligation(event, period, None)
