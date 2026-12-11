from datetime import date

from django.contrib.contenttypes.prefetch import GenericPrefetch
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Prefetch
from django.utils.translation import gettext as _

from apps.accounts.models import Department, User
from apps.analytics.metrics import STATUS_LABELS, UNASSESSED
from apps.analytics.progress import ProgressCalculator
from apps.analytics.queries import (
    EventResult, department_summaries, direction_summaries, filtered_events, filtered_reports, summarize, with_assignments,
)
from apps.core.system_settings import current_settings
from apps.plan.models import EventAssignee
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import Attachment, EventReport


from .permissions import can_export


def date_label(value):
    return value.strftime("%d.%m.%Y") if value else ""


def event_status(report):
    return STATUS_LABELS.get(report.execution_status or UNASSESSED, STATUS_LABELS[UNASSESSED])


def actual_and_target(event, report):
    if event.is_binary:
        actual = {True: _("Да"), False: _("Нет"), None: None}[report.actual_binary]
        return actual, _("Да")
    return report.actual_value, event.target_value


class ExportData:
    @classmethod
    def materialize(cls, user_id, filters):
        # Django TestCase can wrap work in a transaction. Production calls run at the outermost level.
        already_atomic = connection.in_atomic_block
        with transaction.atomic(durable=True):
            if connection.vendor == "postgresql" and not already_atomic:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            user = User.objects.get(pk=user_id)
            if not can_export(user):
                raise ValidationError(_("Доступ к выгрузке отозван."))
            return cls(user, filters)

    def __init__(self, user, filters):
        self.start = date.fromisoformat(filters["start"])
        self.end = date.fromisoformat(filters["end"])
        self.today = DeadlineResolver.local_date()
        assignments = EventAssignee.objects.order_by("-is_lead", "pk").prefetch_related(
            GenericPrefetch("assignable", [Department.objects.all(), User.objects.all()]),
        )
        events = with_assignments(filtered_events(user, filters), assignments)
        reports = EventReport.objects.filter(
            event__in=events, reporting_period__starts_on__lte=self.end, reporting_period__ends_on__gte=self.start,
        ).select_related("reporting_period").order_by("event__direction__number", "event__code",
                                                      "event_id", "reporting_period__starts_on")
        reports = filtered_reports(reports, filters.get("status")).prefetch_related(
            Prefetch("event", queryset=events),
            Prefetch("attachments", queryset=Attachment.objects.filter(deleted_at__isnull=True)
                     .select_related("uploaded_by").order_by("original_name", "version", "pk")),
        )
        self.results = [EventResult(report.event, report) for report in reports if report.event is not None]
        weight = current_settings().partial_weight
        self.summary = summarize(self.results, self.today, weight=weight)
        self.directions = direction_summaries(self.results, self.today, weight=weight)
        self.departments = department_summaries(self.results, self.today, department=filters.get("department"),
                                                weight=weight)

    @property
    def date_range(self):
        return f"{date_label(self.start)} – {date_label(self.end)}"

    def evidence(self):
        for result in self.results:
            for attachment in result.report.attachments.all():
                yield result, attachment

    def event_rows(self):
        for event, report in ((item.event, item.report) for item in self.results):
            actual, target = actual_and_target(event, report)
            late = DeadlineResolver.was_submitted_late(report)
            delay = DeadlineResolver.submission_delay(report)
            deadline = report.submitted_deadline
            if deadline is None and (report.submitted_at is None or delay is not None):
                deadline = DeadlineResolver.effective_deadline(report.reporting_period, report)
            executors = ", ".join(str(row.assignable) for row in event.analytics_assignments if row.assignable)
            yield [
                event.code, str(event.direction), event.title, executors, target, actual,
                ProgressCalculator.percent(event, report),
                date_label(deadline),
                date_label(DeadlineResolver.local_date(report.submitted_at)) if report.submitted_at else None,
                (_("Нет") if late else _("Да")) if late is not None else None,
                event_status(report), report.status_comment, len(report.attachments.all()), str(report.reporting_period),
                event.unit, max(delay, 0) if delay is not None else None,
            ]
