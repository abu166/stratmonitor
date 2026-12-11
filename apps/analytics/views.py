from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_safe

from apps.core.enums import Role
from apps.core.system_settings import current_settings
from apps.plan.models import Event
from apps.plan.tasks import task_summary

from .forms import DashboardFilterForm
from .metrics import DEPARTMENT_HEADERS, STATUS_LABELS
from .queries import DashboardQuery


STATUS_COLORS = {
    "done": "#059669",
    "partial": "#d97706",
    "in_progress": "#0284c7",
    "not_done": "#e11d48",
    "unassessed": "#64748b",
}


def chart_data(data, filters):
    query = {key: getattr(value, "pk", value) for key, value in filters.items() if value}

    def link(**overrides):
        return reverse("plan:index", query=query | {"dashboard_scope": "on"} | overrides)

    def status_link(status, **overrides):
        overrides["status"] = status
        if status == "unassessed":
            overrides["saved_unassessed"] = "on"
        return link(**overrides)

    return {
        "statuses": [{
            "key": key, "label": label, "count": data["summary"].execution.counts[key],
            "url": status_link(key), "color": STATUS_COLORS[key],
        } for key, label in STATUS_LABELS.items()],
        "directions": [{
            "label": str(direction), "counts": summary.execution.counts, "url": link(direction=direction.pk),
            "urls": {key: status_link(key, direction=direction.pk) for key in STATUS_LABELS},
        } for direction, summary in data["directions"]],
        "departments": [{
            "label": department.short_name, "index": summary.execution.index, "onTime": summary.timing.on_time,
            "url": link(department=department.pk),
        } for department, summary in data["departments"] if summary.execution.index is not None],
        "periods": [{"label": str(period), "index": index, "url": link(period=period.pk),
                     "period_detail": f"{period.date_range} · {period.intake_label}"}
                    for period, index in data["periods"]],
        "labels": {"index": _("Индекс исполнения"), "onTime": _("В срок"), "unavailable": _("Нет данных")},
    }


@login_required
@require_safe
def dashboard(request):
    form = DashboardFilterForm(request.GET, events=Event.objects.visible_to(request.user))
    context = {"form": form}
    if request.user.role in {Role.STAFF, Role.DEPT_HEAD}:
        context["my_tasks"] = task_summary(request.user)
    if form.is_valid():
        dashboard_query = DashboardQuery(request.user, form.cleaned_data)
        weight = current_settings(request=request).partial_weight
        data = dashboard_query.run(weight=weight)
        filters = form.cleaned_data | {"period": dashboard_query.period}
        query = {key: getattr(value, "pk", value) for key, value in filters.items() if value}
        context |= data | {
            "active_period": dashboard_query.period,
            "partial_weight": weight,
            "charts": chart_data(data, filters),
            "timeline_assessed": any(index is not None for _, index in data["periods"]),
            "department_headers": DEPARTMENT_HEADERS,
            "department_rows": [
                (department, stats, reverse("plan:index", query=query | {
                    "department": department.pk, "overdue": "on",
                }) if dashboard_query.period else "")
                for department, stats in data["departments"]
            ],
        }
    return render(request, "dashboard/index.html", context)
