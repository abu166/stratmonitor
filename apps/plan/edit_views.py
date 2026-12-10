from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.accounts.models import User
from apps.audit.services import AuditLogger, snapshot
from apps.core.authz import authorize, role_required
from apps.core.enums import AuditAction, Role
from apps.core.forms import DeleteForm

from .forms import AssignmentFormSet, EventForm, ResponsibleForm
from .models import Event
from .permissions import can_assign_responsible, can_manage_event
from .services import assignment_initial, assignment_snapshot, audit_assignments, save_event


def event_scope(view):
    @login_required
    @wraps(view)
    def scoped(request, pk, *args, **kwargs):
        event = get_object_or_404(Event.objects.visible_to(request.user), pk=pk)
        return view(request, event, *args, **kwargs)
    return scoped


@role_required(Role.DSK)
@require_http_methods(["GET", "POST"])
def create(request):
    authorize(request.user, can_manage_event)
    return _edit_form(request)


@event_scope
@role_required(Role.DSK)
@require_http_methods(["GET", "POST"])
def edit(request, event):
    authorize(request.user, can_manage_event, event)
    return _edit_form(request, event)


def _edit_form(request, event=None):
    data = request.POST if request.method == "POST" else None
    try:
        with transaction.atomic():
            if event and data is not None:
                event = get_object_or_404(Event.objects.visible_to(request.user).select_for_update(), pk=event.pk)
            before = snapshot(event, EventForm.Meta.fields) if event else {}
            form = EventForm(data, instance=event)
            assignments = AssignmentFormSet(data, prefix="assignments", initial=assignment_initial(event))
            if data is not None:
                valid_event, valid_assignments = form.is_valid(), assignments.is_valid()
                if valid_event and valid_assignments:
                    saved = save_event(request, form, assignments.selection, before)
                    messages.success(request, _("Мероприятие сохранено."))
                    return redirect("plan:detail", pk=saved.pk)
    except (IntegrityError, ValidationError):
        form.add_error(None, _("Данные изменились. Проверьте код мероприятия, исполнителей и ответственных."))
    return render(request, "events/form.html", {"event": event, "form": form, "assignments": assignments})


@event_scope
@role_required(Role.DSK)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def delete(request, event):
    authorize(request.user, can_manage_event, event)
    form = DeleteForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        event = get_object_or_404(Event.objects.visible_to(request.user).select_for_update(), pk=event.pk)
        event.deleted_at = timezone.now()
        event.save(update_fields=["deleted_at", "updated_at"])
        AuditLogger.record(AuditAction.DELETE, event, request=request, changes={"deleted_at": event.deleted_at})
        messages.success(request, _("Мероприятие удалено."))
        return redirect("plan:index")
    return render(request, "events/delete.html", {"event": event, "form": form})


@event_scope
@require_http_methods(["GET", "POST"])
@transaction.atomic
def responsible(request, event, assignment_id):
    if request.method == "POST":
        event = get_object_or_404(Event.objects.visible_to(request.user).select_for_update(), pk=event.pk)
    assignment = get_object_or_404(event.assignees.all(), pk=assignment_id)
    authorize(request.user, can_assign_responsible, assignment)
    form = ResponsibleForm(request.POST if request.method == "POST" else None, instance=assignment)
    if request.method == "POST" and form.is_valid():
        before = assignment_snapshot(event)
        try:
            with transaction.atomic():
                if assignment.responsible_user_id:
                    assignment.responsible_user = get_object_or_404(
                        User.objects.select_for_update(), pk=assignment.responsible_user_id,
                    )
                form.save()
                audit_assignments(request, event, before)
        except ValidationError as error:
            form.add_error(None, error.messages[0])
        else:
            return redirect("plan:detail", pk=event.pk)
    return render(request, "events/responsible.html", {"event": event, "form": form, "assignment": assignment})
