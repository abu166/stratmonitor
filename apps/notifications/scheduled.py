from collections import defaultdict
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models.functions import Coalesce
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.core.enums import Role
from apps.plan.models import Event
from apps.plan.permissions import executor_assignments
from apps.plan.recipients import executor_users
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import EventReport, ReportingPeriod
from apps.reports.workflow import ReportWorkflow, lock_report

from .models import WEEKLY_DIGEST, NotificationLog
from .services import notify


class DeadlineLadder:
    def __init__(self, today=None):
        self.today = today or DeadlineResolver.local_date()
        self.days = set(settings.STRATMONITOR["ladder_days"])
        self.escalations = {-1, -3}

    def run(self):
        dsk = list(User.objects.filter(role=Role.DSK, is_active=True))
        dates = [self.today + timedelta(days=day) for day in self.days | self.escalations]
        reports = EventReport.objects.filter(
            event__deleted_at__isnull=True, reporting_period__closed_at__isnull=True,
            state__in=ReportWorkflow.editable_states,
        ).alias(due=Coalesce("deadline_override", "reporting_period__submission_deadline")).filter(due__in=dates)
        for report in reports.only("pk", "event_id", "reporting_period_id").iterator():
            self._send(report, dsk)

    @transaction.atomic
    def _send(self, report, dsk):
        report = lock_report(report)
        if (report.event.deleted_at or report.reporting_period.closed_at
                or report.state not in ReportWorkflow.editable_states):
            return
        deadline = DeadlineResolver.effective_deadline(report.reporting_period, report)
        days = (deadline - self.today).days
        if days not in self.days | self.escalations:
            return
        users = list(executor_users(report.event))
        dates = {"code": report.event.code, "period": report.reporting_period, "date": deadline.strftime("%d.%m.%Y")}
        if days in self.escalations:
            log_kind = f"overdue-{abs(days)}"
            kind = "OverdueEscalation"
            if days == -3:
                users.extend(dsk)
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
            notify(new, kind, report.event, text, mail=True, mandatory=days <= 1)


class DigestBuilder:
    def __init__(self, today=None):
        self.today = today or DeadlineResolver.local_date()

    def items(self):
        # The report date defines the horizon, including overdue items still requiring action.
        limit = self.today + timedelta(days=14)
        periods = list(ReportingPeriod.objects.filter(
            closed_at__isnull=True, starts_on__lte=limit,
        ).order_by("starts_on"))
        current = next((period for period in periods if period.starts_on <= self.today <= period.ends_on), None)
        recipients = {}
        items = defaultdict(list)
        users = User.objects.filter(is_active=True, role__in=[Role.DEPT_HEAD, Role.STAFF, Role.OFFICIAL])
        for user in users.iterator():
            events = Event.objects.visible_to(user).match_assignments(executor_assignments(user))
            reports = EventReport.objects.filter(event__in=events, reporting_period__in=periods)
            for report in reports.filter(state__in=ReportWorkflow.editable_states).select_related(
                "event", "reporting_period",
            ):
                due = DeadlineResolver.effective_deadline(report.reporting_period, report)
                if due <= limit:
                    items[user.pk].append((due, report.event, report.reporting_period))
            if current and current.submission_deadline <= limit:
                existing = reports.filter(reporting_period=current).values("event_id")
                for event in events.filter(target_year=current.year).exclude(pk__in=existing):
                    items[user.pk].append((current.submission_deadline, event, current))
            if items[user.pk]:
                recipients[user.pk] = user
        for user_id, user in recipients.items():
            yield user, sorted(items[user_id], key=lambda item: (item[0], item[1].code, item[2].starts_on))

    @staticmethod
    def entries(items):
        for deadline, event, period in items:
            yield event.pk, _("%(date)s · %(code)s · %(title)s · %(period)s") % {
                "date": deadline.strftime("%d.%m.%Y"), "code": event.code, "title": event.title, "period": period,
            }


class WeeklyDigest:
    def __init__(self, today=None):
        self.builder = DigestBuilder(today)

    def run(self):
        for user, items in self.builder.items():
            notify([user], WEEKLY_DIGEST, None, _("Открытые задачи и сроки на ближайшие 14 дней"),
                   mail=True, digest_entries=list(self.builder.entries(items)))
