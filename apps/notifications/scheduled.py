from datetime import date, timedelta

from django.conf import settings
from django.db import transaction
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.core.enums import Role
from apps.plan.models import Event
from apps.plan.recipients import executor_users
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import ReportingPeriod
from apps.reports.obligations import OUTSTANDING_STATES, outstanding_obligations
from apps.reports.workflow import ReportWorkflow, _lock_report_scope

from .models import WEEKLY_DIGEST, NotificationLog, WeeklyDigestMarker
from .services import enqueue_pending_mail, notify


class DeadlineLadder:
    def __init__(self, today=None):
        self.today = today or DeadlineResolver.local_date()
        self.days = set(settings.STRATMONITOR["ladder_days"])
        self.escalations = {-1, -3}

    def run(self):
        dsk = list(User.objects.filter(role=Role.DSK, is_active=True))
        dates = {self.today + timedelta(days=day) for day in self.days | self.escalations}
        enqueue_pending_mail()
        for item in outstanding_obligations(through=max(dates), due_dates=dates):
            self._send(item, dsk)

    @transaction.atomic
    def _send(self, item, dsk):
        try:
            event, period, report = _lock_report_scope(item.event.pk, item.period.pk)
        except (Event.DoesNotExist, ReportingPeriod.DoesNotExist):
            return
        if event.deleted_at or period.closed_at:
            return
        if report and report.state not in OUTSTANDING_STATES:
            return
        deadline = DeadlineResolver.effective_deadline(period, report)
        days = (deadline - self.today).days
        if days not in self.days | self.escalations:
            return
        users = list(executor_users(event))
        if days == -3:
            users.extend(dsk)
        if not users:
            return
        if report is None:
            report = ReportWorkflow(None).ensure_report(event, period)
        dates = {"code": report.event.code, "period": report.reporting_period, "date": deadline.strftime("%d.%m.%Y")}
        if days in self.escalations:
            log_kind = f"overdue-{abs(days)}"
            kind = "OverdueEscalation"
            text = _("Отчёт по мероприятию %(code)s за период %(period)s просрочен. Срок: %(date)s.") % dates
        else:
            log_kind = f"d-{days}"
            kind = "DeadlineReminder"
            text = _("Срок отчёта по мероприятию %(code)s за период %(period)s: %(date)s.") % dates
        new = []
        for user in {user.pk: user for user in users}.values():
            _log, created = NotificationLog.objects.get_or_create(
                user=user, event_report=report, kind=log_kind, defaults={"sent_on": self.today},
            )
            if created:
                new.append(user)
        if new:
            notify(new, kind, report.event, text, mail=True, mandatory=days <= 1, period=period)


class DigestBuilder:
    def __init__(self, today=None):
        self.today = today or DeadlineResolver.local_date()

    def items(self):
        # The report date defines the horizon, including overdue items still requiring action.
        horizon = settings.STRATMONITOR["deadline_horizon_days"]
        limit = self.today + timedelta(days=horizon)
        users = User.objects.filter(is_active=True, role__in=[Role.DEPT_HEAD, Role.STAFF, Role.OFFICIAL])
        for user in users.iterator():
            items = [
                (item.deadline, item.event, item.period)
                for item in outstanding_obligations(user=user, through=limit, due_range=(date.min, limit))
            ]
            if items:
                yield user, sorted(items, key=lambda item: (item[0], item[1].code, item[2].starts_on))

    @staticmethod
    def entries(items):
        for deadline, event, period in items:
            yield event.pk, period.pk, _("%(date)s · %(code)s · %(title)s · %(period)s") % {
                "date": deadline.strftime("%d.%m.%Y"), "code": event.code, "title": event.title, "period": period,
            }


class WeeklyDigest:
    def __init__(self, today=None):
        self.builder = DigestBuilder(today)

    def run(self):
        today = self.builder.today
        horizon = settings.STRATMONITOR["deadline_horizon_days"]
        week_start = today - timedelta(days=today.weekday())
        for user, items in self.builder.items():
            with transaction.atomic():
                _marker, created = WeeklyDigestMarker.objects.get_or_create(user=user, week_start=week_start)
                if created:
                    title = _("Открытые задачи и сроки на ближайшие %(horizon)s дней") % {"horizon": horizon}
                    notify([user], WEEKLY_DIGEST, None, title,
                           mail=True, digest_entries=list(self.builder.entries(items)))
