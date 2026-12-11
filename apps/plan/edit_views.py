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
from apps.core.locking import for_update
from apps.core.revisions import RevisionConflict, RevisionForm, check_revision, show_conflict

from .forms import AssignmentFormSet, EventForm, ResponsibleForm
from .models import Event, lock_directions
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
    form = EventForm(data, instance=event)
    assignments = AssignmentFormSet(data, prefix="assignments", initial=assignment_initial(event))
    if data is not None:
        valid_event, valid_assignments = form.is_valid(), assignments.is_valid()
        if valid_event and valid_assignments:
            try:
                with transaction.atomic():
                    lock_directions({form.cleaned_data["direction"].pk})
                    before = {}
                    if event:
                        current = get_object_or_404(for_update(Event.objects.visible_to(request.user)), pk=event.pk)
                        check_revision(current, form.cleaned_data["revision"])
                        before = snapshot(current, EventForm.Meta.fields)
                    saved = save_event(request, form, assignments.selection, before)
            except RevisionConflict as error:
                response = show_conflict(request, form, error)
                if response is not None:
                    return response
            except (IntegrityError, ValidationError):
                form.add_error(None, _("Данные изменились. Проверьте код мероприятия, исполнителей и ответственных."))
            else:
                messages.success(request, _("Мероприятие сохранено."))
                return redirect("plan:detail", pk=saved.pk)
    return render(request, "events/form.html", {"event": event, "form": form, "assignments": assignments})


@event_scope
@role_required(Role.DSK)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def delete(request, event):
    authorize(request.user, can_manage_event, event)
    form = RevisionForm(request.POST if request.method == "POST" else None, revision=event.revision)
    if request.method == "POST" and form.is_valid():
        event = get_object_or_404(for_update(Event.objects.visible_to(request.user)), pk=event.pk)
        try:
            check_revision(event, form.cleaned_data["revision"])
        except RevisionConflict as error:
            response = show_conflict(request, form, error)
            if response is not None:
                return response
        else:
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
        event = get_object_or_404(for_update(Event.objects.visible_to(request.user)), pk=event.pk)
    assignment = get_object_or_404(event.assignees.all(), pk=assignment_id)
    assignment.event = event
    authorize(request.user, can_assign_responsible, assignment)
    form = ResponsibleForm(request.POST if request.method == "POST" else None, instance=assignment)
    if request.method == "POST" and form.is_valid():
        before = assignment_snapshot(event)
        try:
            with transaction.atomic():
                check_revision(event, form.cleaned_data["revision"])
                if assignment.responsible_user_id:
                    assignment.responsible_user = get_object_or_404(
                        for_update(User.objects.all()), pk=assignment.responsible_user_id,
                    )
                assignment.save(update_fields=["responsible_user"])
                event.save(update_fields=["updated_at"])
                audit_assignments(request, event, before)
        except ValidationError as error:
            response = show_conflict(request, form, error)
            if response is not None:
                return response
        else:
            return redirect("plan:detail", pk=event.pk)
    return render(request, "events/responsible.html", {"event": event, "form": form, "assignment": assignment})
