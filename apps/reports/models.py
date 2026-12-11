from datetime import date

from django.core.exceptions import ValidationError
from django.db import models, router, transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.decimals import validate_portable_decimal
from apps.core.enums import PERIOD_MONTHS, ExecutionStatus, Half, ReportState
from apps.core.locking import for_update
from apps.core.models import RevisionedModel, TimestampedModel


IMMUTABLE_PERIOD = _("Год и номер созданного периода изменить нельзя")


class ReportingPeriodQuerySet(models.QuerySet):
    identity_fields = frozenset({"year", "half", "starts_on", "ends_on"})

    def bulk_create(self, objs, **kwargs):
        if kwargs.get("update_conflicts") and self.identity_fields.intersection(kwargs.get("update_fields") or ()):
            raise ValidationError(IMMUTABLE_PERIOD)
        return super().bulk_create(objs, **kwargs)

    def update(self, **kwargs):
        if self.identity_fields & kwargs.keys():
            raise ValidationError(IMMUTABLE_PERIOD)
        kwargs.setdefault("revision", F("revision") + 1)
        return super().update(**kwargs)


class ReportingPeriod(RevisionedModel):
    objects = ReportingPeriodQuerySet.as_manager()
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
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).first()
            self.validate_identity(previous)
        if self.year is not None and not 1 <= self.year <= 9999:
            raise ValidationError({"year": _("Укажите год от 1 до 9999.")})
        if self.submission_opens_on and self.submission_deadline and self.submission_opens_on > self.submission_deadline:
            raise ValidationError({"submission_deadline": _("Срок должен быть не раньше начала приёма.")})

        self.validate_overrides()

    def validate_overrides(self, using=None):
        if self.pk and self.submission_opens_on and self.reports.using(using).filter(
            deadline_override__lt=self.submission_opens_on,
        ).exists():
            raise ValidationError({
                "submission_opens_on": _("Начало приёма позже индивидуального срока одного или нескольких отчётов."),
            })

    def validate_identity(self, previous):
        if previous and (self.year, self.half) != (previous.year, previous.half):
            raise ValidationError(IMMUTABLE_PERIOD)

    def save(self, *args, **kwargs):
        self.starts_on = date(self.year, 1 if self.half == Half.FIRST else 10, 1)
        self.ends_on = date(self.year, 9, 30) if self.half == Half.FIRST else date(self.year, 12, 31)
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        fields = kwargs.get("update_fields")
        with transaction.atomic(using=using):
            if self.pk:
                previous = for_update(type(self).objects.using(using).filter(pk=self.pk)).first()
                self.validate_identity(previous)
                if (previous and (fields is None or "submission_opens_on" in fields)
                        and previous.submission_opens_on != self.submission_opens_on):
                    self.validate_overrides(using)
            return super().save(*args, **kwargs)

    def __str__(self):
        return _("%(months)s %(year)s") % {"months": PERIOD_MONTHS.get(self.half, ""), "year": self.year}

    @property
    def date_range(self):
        return f"{self.starts_on:%d.%m.%Y}–{self.ends_on:%d.%m.%Y}"

    @property
    def intake_label(self):
        if self.closed_at:
            return _("Приём закрыт")
        if self.submission_opens_on > timezone.localdate():
            return _("Приём начнётся")
        return _("Приём открыт")

    @property
    def option_label(self):
        return _("%(period)s (%(dates)s) · %(intake)s · Начало приёма %(opens)s · Сдать отчёт до %(deadline)s") % {
            "period": self, "dates": self.date_range, "intake": self.intake_label,
            "opens": self.submission_opens_on.strftime("%d.%m.%Y"),
            "deadline": self.submission_deadline.strftime("%d.%m.%Y"),
        }


class EventReport(TimestampedModel, RevisionedModel):
    event = models.ForeignKey("plan.Event", on_delete=models.PROTECT, related_name="reports")
    reporting_period = models.ForeignKey(ReportingPeriod, on_delete=models.PROTECT, related_name="reports")
    state = models.CharField(max_length=12, choices=ReportState, default=ReportState.DRAFT)
    actual_value = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True,
                                       validators=[validate_portable_decimal])
    actual_binary = models.BooleanField(null=True, blank=True)
    executor_comment = models.TextField(blank=True)
    deadline_override = models.DateField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    submitted_deadline = models.DateField(null=True, blank=True)
    submitted_late = models.BooleanField(null=True, blank=True)
    submitted_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="submitted_reports")
    returned_at = models.DateTimeField(null=True, blank=True)
    return_comment = models.TextField(blank=True)
    execution_status = models.CharField(max_length=12, choices=ExecutionStatus, null=True, blank=True)  # noqa: DJ001 - NULL marks an unassessed report per SPEC §3.
    status_comment = models.TextField(blank=True)
    status_set_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="assessed_reports")
    status_set_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "event_reports"
        indexes = [
            models.Index(fields=["state", "submitted_at", "id"], name="report_review_queue"),
            models.Index(fields=["reporting_period", "deadline_override"], name="report_period_override"),
            models.Index(fields=["reporting_period", "execution_status"], name="report_period_status"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["event", "reporting_period"], name="event_period_report_unique"),
            models.CheckConstraint(condition=Q(state__in=ReportState.values), name="report_valid_state"),
            models.CheckConstraint(
                condition=Q(execution_status__isnull=True) | Q(execution_status__in=ExecutionStatus.values),
                name="report_valid_execution_status",
            ),
        ]


class ReportStatusHistory(models.Model):
    event_report = models.ForeignKey(EventReport, on_delete=models.PROTECT, related_name="status_history")
    reviewed_revision = models.PositiveIntegerField(null=True, editable=False)
    from_status = models.CharField(max_length=12, choices=ExecutionStatus, null=True, blank=True)  # noqa: DJ001 - NULL marks the first assessment per SPEC §3.
    to_status = models.CharField(max_length=12, choices=ExecutionStatus)
    comment = models.TextField(blank=True)
    reason = models.TextField(blank=True)
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "report_status_histories"
        constraints = [
            models.CheckConstraint(
                condition=Q(from_status__isnull=True) | Q(from_status__in=ExecutionStatus.values),
                name="history_valid_from_status",
            ),
            models.CheckConstraint(condition=Q(to_status__in=ExecutionStatus.values), name="history_valid_to_status"),
        ]
        ordering = ("-created_at", "-pk")

    def __str__(self):
        return _("Отчёт №%(report)s · %(status)s") % {
            "report": self.event_report_id, "status": self.get_to_status_display(),
        }


class Attachment(TimestampedModel):
    event_report = models.ForeignKey(EventReport, on_delete=models.PROTECT, related_name="attachments")
    original_name = models.CharField(max_length=255)
    disk = models.CharField(max_length=30, default="private")
    path = models.CharField(max_length=255, unique=True)
    mime = models.CharField(max_length=127)
    sha256 = models.CharField(max_length=64)
    size = models.PositiveBigIntegerField()
    version = models.PositiveIntegerField(default=1)
    previous = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True)
    uploaded_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "attachments"
        constraints = [
            models.CheckConstraint(condition=Q(version__gte=1), name="attachment_positive_version"),
            models.UniqueConstraint(fields=["event_report", "original_name", "version"], name="attachment_version_unique"),
        ]
