from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_safe

from apps.accounts.forms import PasswordLinkForm
from apps.accounts.models import User
from apps.accounts.permissions import can_manage_user
from apps.audit.models import AuditLog
from apps.audit.permissions import can_view_audit_log
from apps.audit.services import AuditLogger
from apps.core.authz import authorize, role_required
from apps.core.enums import AuditAction, Role
from apps.core.pagination import paginate
from apps.core.ratelimit import rate_limit
from apps.reports.models import ReportingPeriod
from apps.reports.permissions import can_manage_period

from .forms import AuditFilterForm, ClosePeriodForm, ReopenPeriodForm, RevokeSessionsForm
from .services import revoke_sessions, send_password_link


@role_required(Role.ADMIN)
@require_POST
@rate_limit("password-reset", 5, 60)
def password_link(request, pk):
    form = PasswordLinkForm(request.POST)
    try:
        with transaction.atomic():
            user = get_object_or_404(User.objects.select_for_update(), pk=pk)
            authorize(request.user, can_manage_user, user)
            if form.is_valid():
                send_password_link(request, user)
            messages.success(request, _("Ссылка «Установить пароль» поставлена в очередь на отправку."))
    except ValidationError as error:
        messages.error(request, error.messages[0])
    return redirect("adminpanel:users_edit", pk=pk)


@role_required(Role.ADMIN)
@require_POST
@transaction.atomic
def end_sessions(request, pk):
    user = get_object_or_404(User.objects.select_for_update(), pk=pk)
    authorize(request.user, can_manage_user, user)
    if RevokeSessionsForm(request.POST).is_valid():
        revoke_sessions(request, user)
        messages.success(request, _("Все сеансы пользователя завершены."))
    return redirect("adminpanel:users_edit", pk=pk)


@role_required(Role.ADMIN, Role.DSK)
@require_safe
def confirm_period_state(request, pk, *, close):
    period = get_object_or_404(ReportingPeriod, pk=pk)
    authorize(request.user, can_manage_period, period)
    return render(request, "admin/confirm_period.html", {"period": period, "close": close})


@role_required(Role.ADMIN, Role.DSK)
@require_POST
@transaction.atomic
def period_state(request, pk, *, close):
    period = get_object_or_404(ReportingPeriod.objects.select_for_update(), pk=pk)
    authorize(request.user, can_manage_period, period)
    form_type = ClosePeriodForm if close else ReopenPeriodForm
    if form_type(request.POST).is_valid() and close != bool(period.closed_at):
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
    actions = entries.order_by("action").values_list("action", flat=True).distinct()
    form = AuditFilterForm(request.GET, actions=actions)
    if form.is_valid():
        for field, lookup in (
            ("user", "user"), ("action", "action"), ("date_from", "created_at__date__gte"),
            ("date_to", "created_at__date__lte"),
        ):
            value = form.cleaned_data[field]
            if value:
                entries = entries.filter(**{lookup: value})
    return render(request, "admin/audit.html", {"form": form, "page": paginate(request, entries)})
