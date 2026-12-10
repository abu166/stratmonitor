from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_safe

from apps.chat.forms import MessageForm
from apps.chat.permissions import can_post_message, can_read_chat
from apps.chat.services import message_queryset
from apps.core.authz import authorize, role_required
from apps.core.enums import Role
from apps.core.pagination import paginate
from apps.reports.card import evidence_groups, period_history, report_context, selected_period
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
        "can_manage": can_manage_event(request.user), "period": form.cleaned_data.get("period") or period,
    })


@login_required
@require_safe
def detail(request, pk):
    event = get_object_or_404(Event.objects.visible_to(request.user).select_related("direction"), pk=pk)
    authorize(request.user, can_view_event, event)
    return render_card(request, event, tab=request.GET.get("tab", "report"))


def render_card(request, event, *, tab, period=None, forms=None):
    forms = forms or {}
    tabs = {
        "report": _("Отчёт"), "history": _("История периодов"), "documents": _("Документы"),
        "chat": _("Чат"), "journal": _("Журнал"),
    }
    chat_allowed = can_read_chat(request.user, event)
    if tab == "chat":
        authorize(request.user, can_read_chat, event)
    if not chat_allowed:
        del tabs["chat"]
    if tab not in tabs:
        tab = "report"
    context = {}
    if tab == "report":
        context = report_context(request.user, event, period or selected_period(request), forms)
    elif tab == "history":
        context["history_periods"] = period_history(event)
    elif tab == "documents":
        context["evidence_groups"] = evidence_groups(request.user, event)
    elif tab == "chat":
        context["chat_messages"] = message_queryset(event)
        if can_post_message(request.user, event):
            context["chat_form"] = forms.get("chat") or MessageForm()
    assignments = event.assignees.select_related("responsible_user").prefetch_related("assignable").order_by("-is_lead", "pk")
    return render(request, "events/detail.html", {
        "event": event,
        "assignments": [(row, can_assign_responsible(request.user, row)) for row in assignments],
        "observers": event.observers.select_related("user").order_by("user__last_name", "user_id"),
        "tabs": tabs, "tab": tab, "can_manage": can_manage_event(request.user, event),
        "journal": paginate(request, event_audit(event)) if tab == "journal" else None,
        **context,
    })


@role_required(Role.DEPT_HEAD, Role.STAFF, Role.OFFICIAL)
@require_safe
def tasks(request):
    return render(request, "events/tasks.html", {"groups": task_groups(request.user)})
