from collections import defaultdict
from datetime import timedelta

from django.conf import settings
from django.db.models import Count, Q

from apps.accounts.models import Department
from apps.plan.models import Direction
from apps.plan.visibility import assignment_types
from apps.reports.models import EventReport
from apps.reports.obligations import UNASSESSED, reporting_rows, unassessed_filter

from .aggregates import ranked_departments, summary, summary_counts, with_timing


def reporting_summaries(events, periods, *, filters, today, weight):
    status = filters.get("status")
    through = today + timedelta(days=settings.STRATMONITOR["deadline_horizon_days"])
    department_type, _ = assignment_types()
    department_conditions = {"assignees__assignable_type": department_type}
    if department := filters.get("department"):
        department_conditions["assignees__assignable_id"] = getattr(department, "pk", department)
    department_field = "assignees__assignable_id"
    totals = empty_counts()
    directions, departments = defaultdict(empty_counts), defaultdict(empty_counts)
    for period in periods:
        rows, deadline, obligation = reporting_rows(events, period, status=status, through=through)
        timed = with_timing(rows, prefix="period_report__", effective_deadline=deadline)
        counts = summary_counts(
            prefix="period_report__", obligation=obligation, overdue=obligation & Q(report_deadline__lt=today),
        )
        for row in timed.values("direction_id").annotate(**counts):
            add_counts(directions[row["direction_id"]], row, counts)
            add_counts(totals, row, counts)
        for row in timed.filter(**department_conditions).values(department_field).annotate(**counts):
            add_counts(departments[row[department_field]], row, counts)

    if len(periods) > 1:
        matching = matching_events(events, periods, status)
        totals["assigned"] = set_assigned(
            directions, matching.values("direction_id").annotate(assigned=Count("pk")), "direction_id",
        )
        set_assigned(departments, matching.filter(**department_conditions).values(department_field).annotate(
            assigned=Count("pk"),
        ), department_field)

    return (
        summary(totals, weight),
        [(item, summary(directions[item.pk], weight)) for item in Direction.objects.filter(pk__in=directions)],
        ranked_departments([
            (item, summary(departments[item.pk], weight)) for item in Department.objects.filter(pk__in=departments)
        ]),
    )


def empty_counts():
    counts = summary_counts(prefix="period_report__", obligation=Q(pk__in=[]), overdue=Q(pk__in=[]))
    return dict.fromkeys(counts, 0) | {"total_delay": timedelta()}


def add_counts(group, row, counts):
    for key in counts:
        if row[key] is not None:
            group[key] += row[key]


def set_assigned(groups, rows, field):
    total = 0
    for row in rows:
        groups[row[field]]["assigned"] = row["assigned"]
        total += row["assigned"]
    return total


def matching_events(events, periods, status):
    events = events.order_by()
    if not periods:
        return events.none()
    reports = EventReport.objects.filter(
        event_id__in=events.values("pk"), reporting_period__in=periods,
    ).order_by()
    if status == UNASSESSED:
        fully_assessed = reports.exclude(unassessed_filter("execution_status")).values("event_id").annotate(
            assessed=Count("pk"),
        ).filter(assessed=len(periods))
        return events.exclude(pk__in=fully_assessed.values("event_id"))
    if status:
        return events.filter(pk__in=reports.filter(execution_status=status).values("event_id"))
    return events
