from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_safe

from apps.core.authz import authorize, role_required
from apps.core.enums import Role
from apps.core.pagination import paginate
from apps.reports.deadlines import DeadlineResolver

from .forms import EventFilterForm
from .models import Event
from .permissions import can_assign_responsible, can_manage_event, can_view_event
from .queries import event_audit, event_list, task_groups


@login_required
@require_safe
def index(request):
    visible = Event.objects.visible_to(request.user)
    period = DeadlineResolver.current_period()
    form = EventFilterForm(request.GET, events=visible, current_period=period)
    form.is_valid()
    return render(request, "events/list.html", {
        "page": paginate(request, event_list(visible, form, period)), "form": form,
        "can_manage": can_manage_event(request.user),
    })


@login_required
@require_safe
def detail(request, pk):
    event = get_object_or_404(Event.objects.visible_to(request.user).select_related("direction"), pk=pk)
    authorize(request.user, can_view_event, event)
    tabs = {
        "report": _("Отчёт"), "history": _("История периодов"), "documents": _("Документы"),
        "chat": _("Чат"), "journal": _("Журнал"),
    }
    tab = request.GET.get("tab", "report")
    if tab not in tabs:
        tab = "report"
    assignments = event.assignees.select_related("responsible_user").prefetch_related("assignable").order_by("-is_lead", "pk")
    return render(request, "events/detail.html", {
        "event": event,
        "assignments": [(row, can_assign_responsible(request.user, row)) for row in assignments],
        "observers": event.observers.select_related("user").order_by("user__last_name", "user_id"),
        "tabs": tabs, "tab": tab, "can_manage": can_manage_event(request.user, event),
        "journal": paginate(request, event_audit(event)) if tab == "journal" else None,
    })


@role_required(Role.DEPT_HEAD, Role.STAFF, Role.OFFICIAL)
@require_safe
def tasks(request):
    return render(request, "events/tasks.html", {"groups": task_groups(request.user)})
