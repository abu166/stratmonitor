from calendar import Calendar, monthrange
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from itertools import chain

from django.db.models import Q
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy

from apps.core.enums import UNASSESSED_LABEL, ExecutionStatus, ReportState
from apps.plan.models import Event
from apps.plan.navigation import card_url
from apps.plan.queries import annotate_reporting
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import EventReport, ReportingPeriod
from apps.reports.obligations import Obligation, effective_deadline_expression, outstanding_obligations

DAY_PREVIEW_SIZE = 4

WEEKDAYS = (
    gettext_lazy("Пн"), gettext_lazy("Вт"), gettext_lazy("Ср"), gettext_lazy("Чт"),
    gettext_lazy("Пт"), gettext_lazy("Сб"), gettext_lazy("Вс"),
)


def deadline_entry(label, url, *, status=None, show_status=False):
    status = ExecutionStatus(status) if status else None
    return {
        "label": label, "url": url, "color": status.color if status else "bg-slate-100 text-slate-700",
        "status_label": (status.label if status else UNASSESSED_LABEL) if show_status else None,
    }


def calendar_entries(user, start, end, *, through=None, origin=""):
    days = defaultdict(list)
    period = DeadlineResolver.current_period()
    events = Event.objects.visible_to(user)
    for event in annotate_reporting(events.filter(deadline__range=(start, end)), period):
        days[event.deadline].append(deadline_entry(
            _("%(code)s · %(title)s") % {"code": event.code, "title": event.title},
            card_url(event.pk, origin=origin), status=event.current_status, show_status=True,
        ))
    if period:
        outstanding = outstanding_obligations(events=events, period=period, through=through or end, due_range=(start, end))
        reports = EventReport.objects.filter(event__in=events, reporting_period=period).alias(
            effective_deadline=effective_deadline_expression(),
        ).filter(effective_deadline__range=(start, end)).select_related("event", "reporting_period")
        if not period.closed_at:
            reports = reports.filter(state__in=[ReportState.SUBMITTED, ReportState.ACCEPTED])
        for item in chain(outstanding, (Obligation(report.event, period, report) for report in reports)):
            days[item.deadline].append(deadline_entry(
                _("Отчёт · %(code)s") % {"code": item.event.code},
                card_url(item.event.pk, period.pk, origin=origin),
                status=item.report.execution_status if item.report else None, show_status=True,
            ))
    for reporting_period in ReportingPeriod.objects.filter(submission_deadline__range=(start, end)):
        days[reporting_period.submission_deadline].append(deadline_entry(
            reporting_period.option_label, reverse_lazy("plan:index", query={"period": reporting_period.pk}),
        ))
    zone = timezone.get_default_timezone()
    personal = user.personal_events.all()
    if start != date.min:
        midnight = datetime.combine(start, time.min, zone)
        personal = personal.filter(Q(starts_at__gte=midnight) | Q(ends_at__gt=midnight))
    if end != date.max:
        personal = personal.filter(starts_at__lt=datetime.combine(end + timedelta(days=1), time.min, zone))
    personal = personal.order_by("starts_at", "pk")
    for event in personal:
        local = timezone.localtime(event.starts_at)
        until = timezone.localdate(max(event.starts_at, event.ends_at - timedelta(microseconds=1))) if event.ends_at else local.date()
        first, last = max(local.date(), start), min(until, end)
        for offset in range((last - first).days + 1):
            day = first + timedelta(days=offset)
            days[day].append({
                "label": event.title, "time": local if day == local.date() else None,
                "url": reverse_lazy("personal:detail", args=[event.pk]), "color": "bg-indigo-100 text-indigo-800",
            })
    return days


def month_end(month):
    return month.replace(day=monthrange(month.year, month.month)[1])


def month_context(user, month, *, origin=""):
    year, number = month.year, month.month
    end = month_end(month)
    days = calendar_entries(user, month, end, origin=origin)
    def cell(number):
        if not number:
            return {}
        day = month.replace(day=number)
        entries = days.get(day, [])
        return {"day": day, "entries": entries[:DAY_PREVIEW_SIZE], "remaining": max(len(entries) - DAY_PREVIEW_SIZE, 0)}

    weeks = [[cell(day) for day in week] for week in Calendar().monthdayscalendar(year, number)]
    return {
        "month": month, "weekdays": WEEKDAYS, "weeks": weeks,
        "previous": (month - timedelta(days=1)).isoformat()[:7] if month != date.min else None,
        "next_month": (end + timedelta(days=1)).isoformat()[:7] if end != date.max else None,
        "has_entries": bool(days),
    }
