from django.utils import timezone

from .models import ReportingPeriod


class DeadlineResolver:
    @staticmethod
    def current_period(on=None):
        on = on or timezone.localdate()
        return ReportingPeriod.objects.filter(starts_on__lte=on, ends_on__gte=on).first()

    @staticmethod
    def effective_deadline(period, report=None):
        return (report.deadline_override if report else None) or period.submission_deadline

    @staticmethod
    def submissions_open(period, on=None):
        return period.closed_at is None and (on or timezone.localdate()) >= period.submission_opens_on
