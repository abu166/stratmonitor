from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.audit.services import AuditLogger, snapshot
from apps.core.authz import authorize, role_required
from apps.core.enums import AuditAction, Role
from apps.core.locking import for_update, lock_event_actor, lock_users
from apps.core.revisions import RevisionConflict, RevisionForm, check_revision, show_conflict

from .forms import AssignmentFormSet, EventForm, ResponsibleForm
from .models import Event, lock_directions
from .navigation import card_origin, card_url
from .permissions import can_assign_responsible, can_manage_event
from .services import assignment_initial, assignment_snapshot, assignment_user_ids, audit_assignments, save_event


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
                    target_ids = assignment_user_ids(assignments.selection)
                    target_ids.update(user.pk for user in form.cleaned_data["observers"])
                    before = {}
                    if event:
                        current = get_object_or_404(for_update(Event.objects.visible_to(request.user)), pk=event.pk)
                        users = lock_event_actor(request.user, current, *target_ids)
                        authorize(users[request.user.pk], can_manage_event, current)
                        check_revision(current, form.cleaned_data["revision"])
                        before = snapshot(current, EventForm.Meta.fields)
                    else:
                        users = lock_users(request.user, *target_ids, roles=(Role.DSK,))
                        authorize(users[request.user.pk], can_manage_event)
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
        actor = lock_event_actor(request.user, event)[request.user.pk]
        authorize(actor, can_manage_event, event)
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
    origin = card_origin(request)
    period = request.GET.get("period")
    back_url = (origin if origin and request.GET.get("return_to") != "card"
                else card_url(event.pk, period, origin=origin))
    form = ResponsibleForm(request.POST if request.method == "POST" else None, instance=assignment)
    if request.method == "POST" and form.is_valid():
        before = assignment_snapshot(event)
        try:
            with transaction.atomic():
                target_ids = [assignment.responsible_user_id] if assignment.responsible_user_id else []
                users = lock_event_actor(request.user, event, *target_ids)
                authorize(users[request.user.pk], can_assign_responsible, assignment)
                check_revision(event, form.cleaned_data["revision"])
                if assignment.responsible_user_id:
                    target = users.get(assignment.responsible_user_id)
                    if target is None:
                        raise ValidationError(_("Список пользователей изменился. Обновите страницу."))
                    assignment.responsible_user = target
                assignment.save(update_fields=["responsible_user"])
                event.save(update_fields=["updated_at"])
                audit_assignments(request, event, before)
        except ValidationError as error:
            response = show_conflict(request, form, error)
            if response is not None:
                return response
        else:
            if assignment.responsible_user:
                messages.success(request, _("Ответственный за отчёт — %(name)s.") % {"name": assignment.responsible_user})
            else:
                messages.success(request, _("Ответственный за отчёт снят."))
            return redirect(back_url)
    return render(request, "events/responsible.html", {
        "event": event, "form": form, "assignment": assignment, "back_url": back_url,
    })
