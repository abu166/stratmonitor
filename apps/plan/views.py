from functools import partial

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_safe

from apps.audit.pagination import audit_page
from apps.chat.forms import ChatHistoryForm, MessageForm
from apps.chat.permissions import can_post_message, can_read_chat, with_chat_access
from apps.chat.services import CHAT_PAGE_SIZE, message_page
from apps.core.authz import authorize, role_required
from apps.core.enums import Role
from apps.core.pagination import paginate
from apps.reports.card import documents_context, period_history, report_context, selected_period
from apps.reports.deadlines import DeadlineResolver
from apps.reports.permissions import is_report_editor

from .forms import EventFilterForm
from .models import Event
from .navigation import card_origin, card_url
from .permissions import can_assign_responsible, can_manage_event
from .queries import event_audit, event_list
from .tasks import task_groups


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
    visible = Event.objects.visible_to(request.user).select_related("direction")
    event = get_object_or_404(with_chat_access(visible, request.user), pk=pk)
    return render_card(request, event, tab=request.GET.get("tab", "report"))


def render_card(request, event, *, tab, period=None, forms=None):
    """Render an event already scoped through visible_to at the route boundary."""
    forms = forms or {}
    tabs = {
        "report": _("Отчёт"), "history": _("История периодов"), "documents": _("Документы"),
        "chat": _("Чат"), "journal": _("Журнал"),
    }
    read_chat = partial(can_read_chat, event_is_visible=True)
    if tab == "chat":
        authorize(request.user, read_chat, event)
        chat_allowed = True
    else:
        chat_allowed = read_chat(request.user, event)
    if not chat_allowed:
        del tabs["chat"]
    if tab not in tabs:
        tab = "report"
    period = period or selected_period(request)
    period_id = period.pk if period else None
    origin = card_origin(request)
    context = {"period": period}
    if tab in {"report", "documents"}:
        can_edit_event = is_report_editor(request.user, event, event_is_visible=True)
    if tab == "report":
        context = report_context(request.user, event, period, forms,
                                 can_edit_event=can_edit_event)
    elif tab == "history":
        context["history_periods"] = period_history(event)
    elif tab == "documents":
        context = documents_context(request, event, period, can_edit_event=can_edit_event)
    elif tab == "chat":
        cursor = ChatHistoryForm(request.GET)
        cursor.is_valid()
        before = cursor.cleaned_data.get("before")
        context["chat_messages"], older = message_page(event, before=before)
        context["chat_latest_url"] = card_url(event.pk, period_id, tab="chat", origin=origin)
        if older is not None:
            context["chat_older_url"] = card_url(event.pk, period_id, tab="chat", origin=origin, before=older)
        context["poll_chat"] = before is None
        context["chat_config"] = {
            "poll": reverse("plan:chat:updates", args=[event.pk]),
            "history": context["chat_latest_url"], "size": CHAT_PAGE_SIZE,
        }
        if can_post_message(request.user, event, chat_is_readable=True):
            context["chat_form"] = forms.get("chat") or MessageForm()
    assignments = event.assignees.select_related("responsible_user").prefetch_related("assignable").order_by("-is_lead", "pk")
    return render(request, "events/detail.html", {
        "event": event,
        "assignments": [(row, can_assign_responsible(request.user, row, event_is_visible=True)) for row in assignments],
        "observers": event.observers.select_related("user").order_by("user__last_name", "user_id"),
        "tabs": [(key, label, card_url(event.pk, period_id, tab=key, origin=origin)) for key, label in tabs.items()],
        "tab": tab, "can_manage": can_manage_event(request.user, event),
        "origin": origin, "back_url": origin or reverse("plan:index", query={"period": period_id} if period else None),
        "from_review": origin.partition("?")[0] == reverse("review"),
        "journal": audit_page(request, event_audit(event), id_field="audit_id") if tab == "journal" else None,
        **context,
    })


@role_required(Role.DEPT_HEAD, Role.STAFF, Role.OFFICIAL)
@require_safe
def tasks(request):
    return render(request, "events/tasks.html", {"groups": task_groups(request)})
