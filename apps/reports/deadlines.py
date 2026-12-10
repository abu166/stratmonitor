from django.utils import timezone

from .models import ReportingPeriod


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
    def is_late(cls, report, submitted_at):
        return cls.local_date(submitted_at) > cls.effective_deadline(report.reporting_period, report)

    @classmethod
    def submission_delay(cls, report):
        if report.submitted_at is None:
            return None
        day = cls.local_date(report.submitted_at)
        if report.submitted_deadline:
            return (day - report.submitted_deadline).days
        if report.submitted_late is not None:
            return None
        return (day - cls.effective_deadline(report.reporting_period, report)).days

    @classmethod
    def was_submitted_late(cls, report):
        delay = cls.submission_delay(report)
        return report.submitted_late if delay is None else delay > 0

    @staticmethod
    def local_date(value=None):
        return timezone.localdate(value, timezone.get_default_timezone())
