from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_safe

from apps.core.authz import authorize

from .forms import MonthForm, PersonalEventDeleteForm, PersonalEventForm
from .models import PersonalEvent
from .permissions import can_delete_personal_event, can_edit_personal_event, can_view_personal_event
from .queries import month_context


@login_required
@require_safe
def index(request):
    form = MonthForm(request.GET)
    form.is_valid()
    month = form.cleaned_data.get("month") or timezone.localdate().replace(day=1)
    return render(request, "calendar/index.html", month_context(request.user, month) | {"month_form": form})


@login_required
@require_safe
def detail(request, pk):
    event = get_object_or_404(request.user.personal_events.all(), pk=pk)
    authorize(request.user, can_view_personal_event, event)
    return render(request, "calendar/personal_detail.html", {"event": event})


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def edit(request, pk=None):
    event = PersonalEvent(user=request.user)
    if pk is not None:
        events = request.user.personal_events.all()
        if request.method == "POST":
            events = events.select_for_update()
        event = get_object_or_404(events, pk=pk)
    authorize(request.user, can_edit_personal_event, event)
    previous_reminder = event.remind_at
    form = PersonalEventForm(request.POST if request.method == "POST" else None, instance=event)
    if request.method == "POST" and form.is_valid():
        saved = form.save(commit=False)
        if saved.remind_at != previous_reminder:
            saved.reminded_at = None
        saved.save()
        return redirect("personal:detail", pk=saved.pk)
    return render(request, "calendar/personal_form.html", {"event": event, "form": form})


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def delete(request, pk):
    events = request.user.personal_events.all()
    if request.method == "POST":
        events = events.select_for_update()
    event = get_object_or_404(events, pk=pk)
    authorize(request.user, can_delete_personal_event, event)
    if request.method == "POST" and PersonalEventDeleteForm(request.POST).is_valid():
        month = timezone.localtime(event.starts_at).strftime("%Y-%m")
        event.delete()
        messages.success(request, _("Личное событие удалено."))
        return redirect(reverse("calendar", query={"month": month}))
    return render(request, "calendar/personal_delete.html", {"event": event})
