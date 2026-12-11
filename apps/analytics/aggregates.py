from datetime import timedelta

from django.db.models import Case, Count, DateField, DurationField, ExpressionWrapper, F, Q, Sum, Value, When
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.core.enums import ExecutionStatus, ReportState

from .metrics import UNASSESSED, ExecutionIndex, Summary, Timeliness


def execution_counts(field, *, report_pk="pk"):
    return {
        f"number_{status}": Count("pk", filter=Q(**{field: status}))
        for status in ExecutionStatus.values
    } | {"saved_reports": Count(report_pk)}


def execution_index(row, weight):
    counts = {status: row[f"number_{status}"] for status in ExecutionStatus.values}
    counts[UNASSESSED] = row["saved_reports"] - sum(counts.values())
    return ExecutionIndex.from_counts(counts, weight=weight)


def with_timing(rows, *, prefix, effective_deadline):
    zone = timezone.get_default_timezone()
    recorded_deadline = f"{prefix}submitted_deadline"
    recorded_late = f"{prefix}submitted_late"
    return rows.alias(
        submitted_day=TruncDate(f"{prefix}submitted_at", tzinfo=zone),
        counted_deadline=Case(
            When(**{f"{recorded_deadline}__isnull": False}, then=F(recorded_deadline)),
            When(**{f"{recorded_late}__isnull": True}, then=effective_deadline),
            default=Value(None), output_field=DateField(),
        ),
    ).annotate(delay=ExpressionWrapper(F("submitted_day") - F("counted_deadline"), output_field=DurationField()))


def summary_counts(*, prefix="", assigned_field="pk", obligation, overdue):
    late = Q(delay__gt=timedelta(0))
    submitted = Q(**{f"{prefix}submitted_at__isnull": False})
    return execution_counts(f"{prefix}execution_status", report_pk=f"{prefix}pk") | {
        "assigned": Count(assigned_field, distinct=True),
        "missing_reports": Count("pk", filter=obligation & Q(**{f"{prefix}pk__isnull": True})),
        "reviewing": Count("pk", filter=Q(**{f"{prefix}state": ReportState.SUBMITTED})),
        "overdue": Count("pk", filter=overdue),
        "submitted": Count("pk", filter=submitted),
        "on_time": Count("pk", filter=submitted & (
            Q(delay__lte=timedelta(0)) | Q(delay__isnull=True, **{f"{prefix}submitted_late": False})
        )),
        "late": Count("pk", filter=late),
        "total_delay": Sum("delay", filter=late),
    }


def summary(row, weight):
    timing = Timeliness.from_totals(
        row["on_time"], row["submitted"], (row["total_delay"] or timedelta()).days, row["late"], row["overdue"],
    )
    return Summary(
        row["assigned"], execution_index(row, weight), timing, row["reviewing"],
        row["saved_reports"], row["missing_reports"],
    )


def ranked_departments(rows):
    return sorted(rows, key=lambda row: (
        -(row[1].execution.ratio if row[1].execution.ratio is not None else -1),
        -(row[1].timing.on_time_ratio if row[1].timing.on_time_ratio is not None else -1),
        row[0].short_name.casefold(), row[0].pk,
    ))
