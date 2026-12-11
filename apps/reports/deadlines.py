from dataclasses import dataclass
from datetime import date

from django.utils import timezone

from .models import ReportingPeriod


@dataclass(frozen=True)
class SubmissionTiming:
    submitted_on: date | None
    deadline: date | None
    delay: int | None
    late: bool | None


class DeadlineResolver:
    @staticmethod
    def current_period(on=None):
        on = on or DeadlineResolver.local_date()
        return ReportingPeriod.objects.filter(starts_on__lte=on, ends_on__gte=on).first()

    @staticmethod
    def effective_deadline(period, report=None):
        return (report.deadline_override if report else None) or period.submission_deadline

    @staticmethod
    def submissions_open(period, on=None):
        return period.closed_at is None and (on or DeadlineResolver.local_date()) >= period.submission_opens_on

    @classmethod
    def submission_timing(cls, report):
        submitted_on = cls.local_date(report.submitted_at) if report.submitted_at else None
        deadline = report.submitted_deadline
        late = report.submitted_late
        if deadline is None and (submitted_on is None or late is None):
            deadline = cls.effective_deadline(report.reporting_period, report)
        delay = (submitted_on - deadline).days if submitted_on and deadline else None
        return SubmissionTiming(submitted_on, deadline, delay, late if delay is None else delay > 0)

    @staticmethod
    def local_date(value=None):
        return timezone.localdate(value, timezone.get_default_timezone())
