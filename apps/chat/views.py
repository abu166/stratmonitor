from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_safe

from apps.core.authz import authorize
from apps.core.ratelimit import rate_limit
from apps.plan.edit_views import event_scope

from .forms import MessageCursorForm, MessageForm
from .permissions import can_post_message, can_read_chat
from .services import message_queryset, post_message


@event_scope
@require_safe
def updates(request, event):
    authorize(request.user, can_read_chat, event)
    cursor = MessageCursorForm(request.GET)
    if not cursor.is_valid():
        return JsonResponse({"error": _("Некорректный номер сообщения.")}, status=400)
    rows = message_queryset(event).filter(pk__gt=cursor.cleaned_data["after"] or 0)[:100]
    response = JsonResponse({"messages": [{
        "id": str(row.pk), "body": row.body, "author": row.user.get_full_name() if row.user else _("Система"),
        "time": timezone.localtime(row.created_at).strftime("%d.%m.%Y %H:%M"),
    } for row in rows]})
    response["Cache-Control"] = "private, no-store"
    return response


@event_scope
@require_POST
def post(request, event):
    authorize(request.user, can_post_message, event)
    return save_message(request, event)


@rate_limit("chat", 20, 60)
def save_message(request, event):
    form = MessageForm(request.POST)
    if not form.is_valid():
        from apps.plan.views import render_card

        return render_card(request, event, tab="chat", forms={"chat": form})
    post_message(event, request.user, form.cleaned_data["body"])
    query = {"tab": "chat"}
    if period := request.GET.get("period"):
        query["period"] = period
    return redirect(reverse("plan:detail", kwargs={"pk": event.pk}, query=query, fragment="chat-end"))
