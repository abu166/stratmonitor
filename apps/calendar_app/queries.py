from calendar import Calendar, monthrange
from collections import defaultdict
from datetime import date, timedelta
from itertools import chain

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy

from apps.core.enums import ExecutionStatus, ReportState
from apps.plan.models import Event
from apps.plan.queries import annotate_reporting
from apps.reports.deadlines import DeadlineResolver
from apps.reports.models import EventReport, ReportingPeriod
from apps.reports.obligations import Obligation, outstanding_obligations

WEEKDAYS = (
    gettext_lazy("Пн"), gettext_lazy("Вт"), gettext_lazy("Ср"), gettext_lazy("Чт"),
    gettext_lazy("Пт"), gettext_lazy("Сб"), gettext_lazy("Вс"),
)


def deadline_entry(label, url, *, status=None, show_status=False):
    status = ExecutionStatus(status) if status else None
    return {
        "label": label, "url": url, "color": status.color if status else "bg-slate-100 text-slate-700",
        "status_label": (status.label if status else _("Не оценено")) if show_status else None,
    }


def calendar_entries(user, start, end):
    days = defaultdict(list)
    period = DeadlineResolver.current_period()
    events = Event.objects.visible_to(user)
    for event in annotate_reporting(events.filter(deadline__range=(start, end)), period):
        days[event.deadline].append(deadline_entry(
            _("%(code)s · %(title)s") % {"code": event.code, "title": event.title},
            reverse("plan:detail", args=[event.pk]), status=event.current_status, show_status=True,
        ))
    if period:
        outstanding = outstanding_obligations(events=events, period=period, through=end, due_range=(start, end))
        reports = EventReport.objects.filter(event__in=events, reporting_period=period).filter(
            Q(deadline_override__range=(start, end))
            | Q(deadline_override__isnull=True, reporting_period__submission_deadline__range=(start, end)),
        ).select_related("event", "reporting_period")
        if not period.closed_at:
            reports = reports.filter(state__in=[ReportState.SUBMITTED, ReportState.ACCEPTED])
        for item in chain(outstanding, (Obligation(report.event, period, report) for report in reports)):
            days[item.deadline].append(deadline_entry(
                _("Отчёт · %(code)s") % {"code": item.event.code},
                reverse("plan:detail", args=[item.event.pk], query={"period": period.pk}),
                status=item.report.execution_status if item.report else None, show_status=True,
            ))
    for reporting_period in ReportingPeriod.objects.filter(submission_deadline__range=(start, end)):
        days[reporting_period.submission_deadline].append(deadline_entry(
            _("Приём отчётов · %(period)s") % {"period": reporting_period}, reverse("plan:index", query={"period": reporting_period.pk}),
        ))
    personal = user.personal_events.filter(starts_at__date__lte=end).filter(
        Q(starts_at__date__gte=start) | Q(ends_at__date__gte=start),
    ).order_by("starts_at", "pk")
    for event in personal:
        local = timezone.localtime(event.starts_at)
        until = timezone.localdate(max(event.starts_at, event.ends_at - timedelta(microseconds=1))) if event.ends_at else local.date()
        first, last = max(local.date(), start), min(until, end)
        for offset in range((last - first).days + 1):
            day = first + timedelta(days=offset)
            days[day].append({
                "label": event.title, "time": local if day == local.date() else None,
                "url": reverse("personal:detail", args=[event.pk]), "color": "bg-indigo-100 text-indigo-800",
            })
    return days


def month_context(user, month):
    year, number = month.year, month.month
    end = date(year, number, monthrange(year, number)[1])
    days = calendar_entries(user, month, end)
    weeks = [[{
        "day": day, "entries": days.get(date(year, number, day), []) if day else [],
    } for day in week] for week in Calendar().monthdayscalendar(year, number)]
    return {
        "month": month, "weekdays": WEEKDAYS, "weeks": weeks,
        "previous": (month - timedelta(days=1)).strftime("%Y-%m") if month != date.min else None,
        "next_month": (end + timedelta(days=1)).strftime("%Y-%m") if end != date.max else None,
        "agenda": sorted(days.items()),
    }
