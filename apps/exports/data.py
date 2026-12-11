from contextlib import contextmanager
from datetime import date
from itertools import groupby
from operator import attrgetter, itemgetter

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Case, Count, OuterRef, Q, Subquery, When
from django.utils.translation import gettext as _
from psycopg import IsolationLevel

from apps.accounts.models import Department, User
from apps.analytics.reporting import matching_events, reporting_summaries
from apps.analytics.metrics import STATUS_LABELS, UNASSESSED
from apps.analytics.progress import ProgressCalculator
from apps.analytics.queries import filtered_events, filtered_reports
from apps.core.system_settings import current_settings
from apps.plan.visibility import assignment_types
from apps.reports.deadlines import DeadlineResolver
from apps.reports.exchange import period_key
from apps.reports.models import Attachment, EventReport, ReportingPeriod

from .permissions import can_export

REPORT_ORDER = (
    "event__direction__number", "event__code", "event_id", "reporting_period__starts_on",
)


def date_label(value):
    return f"{value.day:02}.{value.month:02}.{value.year:04}" if value else ""


def event_status(report):
    return STATUS_LABELS.get(report.execution_status or UNASSESSED, STATUS_LABELS[UNASSESSED])


def actual_and_target(event, report):
    if event.is_binary:
        actual = {True: _("Да"), False: _("Нет"), None: None}[report.actual_binary]
        return actual, _("Да")
    return report.actual_value, event.target_value


class ExportData:
    @classmethod
    @contextmanager
    def snapshot(cls, user_id, filters):
        driver = None
        if connection.vendor == "postgresql" and not connection.in_atomic_block:
            connection.ensure_connection()
            driver = connection.connection
            previous = driver.isolation_level
            driver.isolation_level = IsolationLevel.REPEATABLE_READ
        try:
            with transaction.atomic(durable=True):
                user = User.objects.get(pk=user_id)
                if not can_export(user):
                    raise ValidationError(_("Доступ к выгрузке отозван."))
                yield cls(user, filters)
        finally:
            if driver is not None:
                driver.isolation_level = previous

    def __init__(self, user, filters):
        self.start = date.fromisoformat(filters["start"])
        self.end = date.fromisoformat(filters["end"])
        self.today = DeadlineResolver.local_date()
        self.filters = filters
        self.events = filtered_events(user, filters).order_by()
        self.periods = list(ReportingPeriod.objects.filter(
            starts_on__lte=self.end, ends_on__gte=self.start,
        ).order_by("starts_on"))
        self.summary_events = matching_events(self.events, self.periods, filters.get("status"))
        self.reports = filtered_reports(EventReport.objects.filter(
            event_id__in=self.events.values("pk"),
            reporting_period__in=self.periods,
        ).order_by(), filters.get("status"))
        self.attachments = Attachment.objects.filter(
            event_report_id__in=self.reports.values("pk"), deleted_at__isnull=True,
        ).order_by()
        self.department = filters.get("department")
        self.department_name = (Department.objects.filter(pk=self.department).values_list("name", flat=True).first()
                                if self.department else _("Все подразделения"))
        self.weight = current_settings().partial_weight

    @property
    def date_range(self):
        return f"{date_label(self.start)} – {date_label(self.end)}"

    def summaries(self):
        return reporting_summaries(
            self.events, self.periods, filters=self.filters, today=self.today, weight=self.weight,
        )

    def plan_titles(self):
        return list(self.summary_events.values_list("strategic_plan__title", flat=True).order_by(
            "strategic_plan__title",
        ).distinct())

    def source_ids(self):
        return (
            list(self.summary_events.values_list("pk", flat=True).iterator(chunk_size=500)),
            list(self.attachments.values_list("pk", flat=True).iterator(chunk_size=500)),
        )

    def archive_folders(self):
        return self.attachments.values_list(
            "event_report__event_id", "event_report__event__direction__number", "event_report__event__direction__title",
            "event_report__event__code",
        ).distinct().iterator(chunk_size=500)

    def archive_names(self):
        return self.attachments.order_by(
            *(f"event_report__{field}" for field in REPORT_ORDER), "original_name", "version", "pk",
        ).values_list(
            "pk", "event_report__event_id", "event_report__reporting_period__year",
            "event_report__reporting_period__half", "version", "original_name", "size",
        ).iterator(chunk_size=500)

    def archive_sources(self):
        return self.attachments.only("event_report", "path", "size").iterator(chunk_size=500)

    def evidence(self, *, direction_id=None):
        files = self.attachments
        if direction_id is not None:
            files = files.filter(event_report__event__direction_id=direction_id)
        return files.select_related("event_report__event__direction", "event_report__reporting_period", "uploaded_by").only(
            "event_report", "original_name", "version", "path", "size", "sha256", "created_at",
            "event_report__event__code", "event_report__event__direction__number", "event_report__event__direction__title",
            "event_report__reporting_period__year", "event_report__reporting_period__half",
            "uploaded_by__first_name", "uploaded_by__last_name", "uploaded_by__patronymic", "uploaded_by__email",
        ).order_by(*(f"event_report__{field}" for field in REPORT_ORDER), "original_name", "version", "pk").iterator(chunk_size=500)

    def report_rows(self, *, direction_id=None):
        rows = self.reports
        if direction_id is not None:
            rows = rows.filter(event__direction_id=direction_id)
        return rows.select_related("event__direction", "reporting_period").order_by(*REPORT_ORDER)

    def executors(self):
        department_type, user_type = assignment_types()
        department = Department.objects.filter(pk=OuterRef("assignees__assignable_id")).order_by().values("name")
        person = User.objects.filter(pk=OuterRef("assignees__assignable_id")).order_by()
        person_fields = ("email", "first_name", "last_name", "patronymic")
        person_columns = {
            f"executor_{field}": Case(When(assignees__assignable_type=user_type, then=Subquery(person.values(field))))
            for field in person_fields
        }
        # The outer join yields a row for events without executors as well. Both streams use the same event order.
        rows = self.events.filter(pk__in=self.reports.values("event_id")).annotate(
            department_name=Case(When(assignees__assignable_type=department_type, then=Subquery(department))),
            **person_columns,
        ).order_by("direction__number", "code", "pk", "-assignees__is_lead", "assignees__pk").values_list(
            "pk", "department_name", *person_columns,
        )
        for event_id, assignments in groupby(rows.iterator(chunk_size=500), key=itemgetter(0)):
            names = (
                User(email=email, first_name=first, last_name=last, patronymic=patronymic).get_full_name()
                if email is not None else department_name
                for _, department_name, email, first, last, patronymic in assignments
            )
            yield event_id, ", ".join(name for name in names if name is not None)

    def event_rows(self):
        rows = self.report_rows().annotate(file_count=Count("attachments", filter=Q(attachments__deleted_at__isnull=True)))
        reports = groupby(rows.iterator(chunk_size=500), key=attrgetter("event_id"))
        for (event_id, group), (executor_event_id, executors) in zip(reports, self.executors(), strict=True):
            if event_id != executor_event_id:
                raise ValueError("Report and executor streams have different event order.")
            for report in group:
                event = report.event
                actual, target = actual_and_target(event, report)
                delay = DeadlineResolver.submission_delay(report)
                late = report.submitted_late if delay is None else delay > 0
                deadline = report.submitted_deadline
                if deadline is None and (report.submitted_at is None or delay is not None):
                    deadline = DeadlineResolver.effective_deadline(report.reporting_period, report)
                yield [
                    event.code, str(event.direction), event.title, executors, target, actual,
                    ProgressCalculator.percent(event, report), date_label(deadline),
                    date_label(DeadlineResolver.local_date(report.submitted_at)) if report.submitted_at else None,
                    (_("Нет") if late else _("Да")) if late is not None else None,
                    event_status(report), report.status_comment, report.file_count, str(report.reporting_period),
                    event.unit, max(delay, 0) if delay is not None else None,
                ]

    def exchange_rows(self):
        for report in self.report_rows().iterator(chunk_size=500):
            event, period = report.event, report.reporting_period
            actual, _ = actual_and_target(event, report)
            yield [
                str(event.strategic_plan_id), event.code, period_key(period), event.direction.number,
                event.get_target_type_display(), event.target_value, actual, event.unit,
                date_label(event.deadline), date_label(DeadlineResolver.effective_deadline(period, report)),
                report.executor_comment, report.status_comment, event_status(report),
            ]
