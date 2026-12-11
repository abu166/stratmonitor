from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_safe

from apps.core.authz import authorize
from apps.core.locking import for_update
from apps.core.pagination import paginate
from apps.core.revisions import RevisionConflict, check_revision, show_conflict
from apps.core.submissions import claim_submission, remember_result

from .forms import MonthForm, PersonalEventCreateForm, PersonalEventDeleteForm, PersonalEventEditForm
from .models import PersonalEvent
from .permissions import can_delete_personal_event, can_edit_personal_event, can_view_personal_event
from .queries import calendar_entries, month_context, month_end


@login_required
@require_safe
def index(request):
    form = MonthForm(request.GET)
    form.is_valid()
    month = form.cleaned_data.get("month") or timezone.localdate().replace(day=1)
    context = month_context(request.user, month, origin=request.get_full_path())
    return render(request, "calendar/index.html", context | {"month_form": form})


@login_required
@require_safe
def agenda(request, day):
    try:
        selected = date.fromisoformat(day)
    except ValueError as error:
        raise Http404 from error
    if selected.isoformat() != day:
        raise Http404
    month = selected.replace(day=1)
    entries = calendar_entries(
        request.user, selected, selected, through=month_end(month), origin=request.get_full_path(),
    ).get(selected, [])
    return render(request, "calendar/agenda.html", {
        "day": selected, "month": month.isoformat()[:7], "page": paginate(request, entries),
    })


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
            events = for_update(events)
        event = get_object_or_404(events, pk=pk)
    authorize(request.user, can_edit_personal_event, event)
    previous_reminder = event.remind_at
    form_type = PersonalEventCreateForm if pk is None else PersonalEventEditForm
    form = form_type(request.POST if request.method == "POST" else None, instance=event)
    if request.method == "POST" and form.is_valid():
        if pk is None:
            submission = claim_submission(request.user, form.cleaned_data["token"], "personal_event")
            if submission.result_id is None:
                remember_result(submission, form.save().pk)
            return redirect("personal:detail", pk=submission.result_id)
        try:
            check_revision(event, form.cleaned_data["revision"])
        except RevisionConflict as error:
            response = show_conflict(request, form, error)
            if response is not None:
                return response
        else:
            saved = form.save(commit=False)
            fields = [*form.Meta.fields, "updated_at"]
            if saved.remind_at != previous_reminder:
                saved.reminded_at = None
                fields.append("reminded_at")
            saved.save(update_fields=fields)
            return redirect("personal:detail", pk=saved.pk)
    return render(request, "calendar/personal_form.html", {"event": event, "form": form})


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def delete(request, pk):
    events = request.user.personal_events.all()
    if request.method == "POST":
        events = for_update(events, delete=True)
    event = get_object_or_404(events, pk=pk)
    authorize(request.user, can_delete_personal_event, event)
    form = PersonalEventDeleteForm(request.POST if request.method == "POST" else None, revision=event.revision)
    if request.method == "POST" and form.is_valid():
        try:
            check_revision(event, form.cleaned_data["revision"])
        except RevisionConflict as error:
            response = show_conflict(request, form, error)
            if response is not None:
                return response
        else:
            month = timezone.localtime(event.starts_at).strftime("%Y-%m")
            event.delete()
            messages.success(request, _("Личное событие удалено."))
            return redirect(reverse("calendar", query={"month": month}))
    return render(request, "calendar/personal_delete.html", {"event": event, "form": form})
