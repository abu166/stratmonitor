from datetime import date

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.core.enums import ExecutionStatus, Half, ReportState
from apps.core.models import TimestampedModel


class ReportingPeriod(models.Model):
    year = models.PositiveSmallIntegerField(_("Год"))
    half = models.PositiveSmallIntegerField(_("Период"), choices=Half)
    starts_on = models.DateField(editable=False)
    ends_on = models.DateField(editable=False)
    submission_opens_on = models.DateField(_("Начало приёма отчётов"))
    submission_deadline = models.DateField(_("Крайний срок приёма"))
    closed_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        db_table = "reporting_periods"
        ordering = ("-year", "-half")
        constraints = [
            models.UniqueConstraint(fields=["year", "half"], name="period_year_half_unique"),
            models.CheckConstraint(condition=Q(year__range=(1, 9999), half__in=Half.values), name="period_year_half_range"),
            models.CheckConstraint(condition=Q(submission_deadline__gte=F("submission_opens_on")), name="period_submission_order"),
            models.CheckConstraint(
                condition=Q(starts_on__year=F("year"), ends_on__year=F("year"), starts_on__day=1) & (
                    Q(half=Half.FIRST, starts_on__month=1, ends_on__month=9, ends_on__day=30)
                    | Q(half=Half.SECOND, starts_on__month=10, ends_on__month=12, ends_on__day=31)
                ),
                name="period_calendar_bounds",
            ),
        ]

    def clean(self):
        if self.year is not None and not 1 <= self.year <= 9999:
            raise ValidationError({"year": _("Укажите год от 1 до 9999.")})
        if self.submission_opens_on and self.submission_deadline and self.submission_opens_on > self.submission_deadline:
            raise ValidationError({"submission_deadline": _("Срок должен быть не раньше начала приёма.")})

    def save(self, *args, **kwargs):
        self.starts_on = date(self.year, 1 if self.half == Half.FIRST else 10, 1)
        self.ends_on = date(self.year, 9, 30) if self.half == Half.FIRST else date(self.year, 12, 31)
        if kwargs.get("update_fields") is not None and {"year", "half"}.intersection(kwargs["update_fields"]):
            kwargs["update_fields"] = {*kwargs["update_fields"], "starts_on", "ends_on"}
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.year} · {self.get_half_display()}"


class EventReport(TimestampedModel):
    event = models.ForeignKey("plan.Event", on_delete=models.PROTECT, related_name="reports")
    reporting_period = models.ForeignKey(ReportingPeriod, on_delete=models.PROTECT, related_name="reports")
    state = models.CharField(max_length=12, choices=ReportState, default=ReportState.DRAFT)
    actual_value = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    actual_binary = models.BooleanField(null=True, blank=True)
    executor_comment = models.TextField(blank=True)
    deadline_override = models.DateField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    submitted_late = models.BooleanField(null=True, blank=True)
    submitted_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="submitted_reports")
    returned_at = models.DateTimeField(null=True, blank=True)
    return_comment = models.TextField(blank=True)
    execution_status = models.CharField(max_length=12, choices=ExecutionStatus, null=True, blank=True)
    status_comment = models.TextField(blank=True)
    status_set_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="assessed_reports")
    status_set_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "event_reports"
        constraints = [models.UniqueConstraint(fields=["event", "reporting_period"], name="event_period_report_unique")]


class ReportStatusHistory(models.Model):
    event_report = models.ForeignKey(EventReport, on_delete=models.CASCADE, related_name="status_history")
    from_status = models.CharField(max_length=12, choices=ExecutionStatus, null=True, blank=True)
    to_status = models.CharField(max_length=12, choices=ExecutionStatus)
    comment = models.TextField(blank=True)
    reason = models.TextField(blank=True)
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "report_status_histories"
        ordering = ("-created_at", "-pk")


class Attachment(TimestampedModel):
    event_report = models.ForeignKey(EventReport, on_delete=models.CASCADE, related_name="attachments")
    original_name = models.CharField(max_length=255)
    disk = models.CharField(max_length=30, default="private")
    path = models.CharField(max_length=255)
    mime = models.CharField(max_length=127)
    sha256 = models.CharField(max_length=64)
    size = models.PositiveBigIntegerField()
    version = models.PositiveIntegerField(default=1)
    previous = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True)
    uploaded_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "attachments"
        constraints = [
            models.CheckConstraint(condition=Q(version__gte=1), name="attachment_positive_version"),
            models.UniqueConstraint(fields=["event_report", "original_name", "version"], name="attachment_version_unique"),
        ]
