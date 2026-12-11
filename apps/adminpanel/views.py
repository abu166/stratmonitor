from datetime import date, datetime, time, timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_safe

from apps.accounts.forms import PasswordLinkForm
from apps.accounts.models import User
from apps.accounts.permissions import can_manage_user
from apps.audit.models import AuditLog
from apps.audit.pagination import audit_page
from apps.audit.permissions import can_view_audit_log
from apps.audit.presentation import audit_entry
from apps.audit.services import AuditLogger
from apps.core.authz import authorize, role_required
from apps.core.enums import AuditAction, Role
from apps.core.locking import for_update, lock_users
from apps.core.revisions import RevisionConflict, check_revision, show_conflict
from apps.core.ratelimit import rate_limit
from apps.reports.models import ReportingPeriod
from apps.reports.permissions import can_manage_period

from .forms import AuditFilterForm, ClosePeriodForm, ReopenPeriodForm, RevokeSessionsForm
from .services import revoke_sessions, send_password_link


@role_required(Role.ADMIN)
@require_safe
def confirm_user_action(request, pk, *, password):
    user = get_object_or_404(User, pk=pk)
    authorize(request.user, can_manage_user, user)
    if password and not user.is_active:
        raise Http404
    route = "adminpanel:password_link" if password else "adminpanel:end_sessions"
    form_type = PasswordLinkForm if password else RevokeSessionsForm
    return render(request, "admin/confirm_user_action.html", {
        "target": user, "password": password, "form": form_type(revision=user.revision),
        "action_url": reverse(route, args=[pk]), "cancel_url": reverse("adminpanel:users_edit", args=[pk]),
    })


@role_required(Role.ADMIN)
@require_POST
@rate_limit("password-reset")
def password_link(request, pk):
    return user_action(request, pk, PasswordLinkForm, send_password_link,
                       _("Ссылка «Установить пароль» поставлена в очередь на отправку."))


@role_required(Role.ADMIN)
@require_POST
def end_sessions(request, pk):
    return user_action(request, pk, RevokeSessionsForm, revoke_sessions, _("Все сеансы пользователя завершены."))


def user_action(request, pk, form_class, action, success):
    form = form_class(request.POST)
    try:
        with transaction.atomic():
            users = lock_users(request.user, pk, roles=(Role.ADMIN,))
            user = users.get(pk)
            if user is None:
                raise Http404
            authorize(request.user, can_manage_user, user)
            if form.is_valid():
                check_revision(user, form.cleaned_data["revision"])
                action(request, user)
                messages.success(request, success)
            else:
                messages.error(request, form.errors["revision"][0])
    except RevisionConflict as error:
        response = show_conflict(request, form, error)
        if response is not None:
            return response
        messages.error(request, error.messages[0])
    except ValidationError as error:
        messages.error(request, error.messages[0])
    return redirect("adminpanel:users_edit", pk=pk)


@role_required(Role.ADMIN, Role.DSK)
@require_safe
def confirm_period_state(request, pk, *, close):
    period = get_object_or_404(ReportingPeriod, pk=pk)
    authorize(request.user, can_manage_period, period)
    form_type = ClosePeriodForm if close else ReopenPeriodForm
    return render(request, "admin/confirm_period.html", {
        "period": period, "close": close, "form": form_type(revision=period.revision),
    })


@role_required(Role.ADMIN, Role.DSK)
@require_POST
@transaction.atomic
def period_state(request, pk, *, close):
    period = get_object_or_404(for_update(ReportingPeriod.objects.all()), pk=pk)
    actor = lock_users(request.user, roles=(Role.ADMIN, Role.DSK))[request.user.pk]
    authorize(actor, can_manage_period, period)
    form_type = ClosePeriodForm if close else ReopenPeriodForm
    form = form_type(request.POST)
    if not form.is_valid():
        return render(request, "admin/confirm_period.html", {"period": period, "close": close, "form": form})
    try:
        check_revision(period, form.cleaned_data["revision"])
    except RevisionConflict as error:
        return show_conflict(request, form, error) or render(
            request, "admin/confirm_period.html", {"period": period, "close": close, "form": form},
        )
    if close != bool(period.closed_at):
        before = period.closed_at
        period.closed_at = timezone.now() if close else None
        period.save(update_fields=["closed_at"])
        AuditLogger.record(
            AuditAction.PERIOD_CLOSED if close else AuditAction.PERIOD_REOPENED, period,
            request=request, changes={"closed_at": {"before": before, "after": period.closed_at}},
        )
        messages.success(request, _("Отчётный период закрыт.") if close else _("Отчётный период открыт повторно."))
    return redirect("adminpanel:periods")


@role_required(Role.ADMIN, Role.DSK)
@require_safe
def audit_view(request):
    authorize(request.user, can_view_audit_log)
    entries = AuditLog.objects.select_related("user")
    form = AuditFilterForm(request.GET)
    if form.is_valid():
        values = form.cleaned_data
        for field in ("user", "action"):
            if values[field]:
                entries = entries.filter(**{field: values[field]})
        zone = timezone.get_default_timezone()
        if values["date_from"] and values["date_from"] > date.min:
            entries = entries.filter(created_at__gte=datetime.combine(values["date_from"], time.min, zone))
        if values["date_to"] and values["date_to"] < date.max:
            end = values["date_to"] + timedelta(days=1)
            entries = entries.filter(created_at__lt=datetime.combine(end, time.min, zone))
    page = audit_page(request, entries)
    page["entries"] = [
        audit_entry(entry, include_request=True, include_mobile=request.user.role == Role.ADMIN)
        for entry in page["entries"]
    ]
    return render(request, "admin/audit.html", {"form": form, "page": page})
