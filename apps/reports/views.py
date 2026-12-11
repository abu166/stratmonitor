from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_safe

from apps.core.authz import authorize, role_required
from apps.core.enums import Role
from apps.core.pagination import paginate
from apps.core.ratelimit import rate_limit
from apps.core.revisions import RevisionConflict, show_conflict
from apps.plan.edit_views import event_scope
from apps.plan.navigation import card_origin, card_url

from .card import report_for
from .deadlines import DeadlineResolver
from .forms import (
    DeadlineForm, ReopenForm, ReportDraftForm, ReportSubmitForm, ReturnForm, ReviewFilterForm,
    StatusForm,
)
from .models import ReportingPeriod
from .permissions import can_edit_report, can_set_status, can_submit_report, is_report_editor
from .queries import review_queue
from .updates import assess_report, save_report_update
from .workflow import ReportEditabilityError, ReportWorkflow


def report_url(request, event, period, anchor=""):
    return card_url(event.pk, period.pk, origin=card_origin(request), fragment=anchor)


def render_invalid(request, event, period, key, form):
    from apps.plan.views import render_card

    return render_card(request, event, tab="report", period=period, forms={key: form})


@event_scope
@require_POST
def update(request, event, period_id, *, submit=False):
    period = get_object_or_404(ReportingPeriod, pk=period_id)
    report = report_for(event, period)
    error = ReportWorkflow.editability_error(period, report.state)
    if not error and submit and not DeadlineResolver.submissions_open(period):
        error = _("Приём отчётов за этот период ещё не начался.")
    authorize(request.user, is_report_editor, event)
    # An otherwise valid stale form must reach the locked comparison before state checks.
    revision = str(report.revision if report.pk else 0)
    if request.POST.get("revision") in (None, revision):
        authorize(request.user, can_submit_report if submit else can_edit_report, report, message=error)
    return save_report(request, report, submit=submit)


@rate_limit("uploads", 30, 60, cost=lambda request: len(request.FILES.getlist("attachments")))
def save_report(request, report, *, submit):
    event, period = report.event, report.reporting_period
    form_class = ReportSubmitForm if submit else ReportDraftForm
    form = form_class(request.POST, request.FILES, report=report)
    if not form.is_valid():
        return render_invalid(request, event, period, "draft", form)
    try:
        save_report_update(request, report, form.cleaned_data, submit=submit)
    except ReportEditabilityError as error:
        messages.error(request, error.messages[0])
        return redirect(report_url(request, event, period))
    except ValidationError as error:
        return show_conflict(request, form, error) or render_invalid(request, event, period, "draft", form)
    messages.success(request, _("Отчёт отправлен на проверку.") if submit else _("Отчёт сохранён."))
    return redirect(report_url(request, event, period))


@event_scope
@role_required(Role.DSK)
@require_POST
def assess(request, event, period_id, *, action):
    period = get_object_or_404(ReportingPeriod, pk=period_id)
    report = report_for(event, period)
    authorize(request.user, can_set_status, report)
    form_class = {"status": StatusForm, "return": ReturnForm, "reopen": ReopenForm, "deadline": DeadlineForm}[action]
    form = form_class(request.POST, report=report) if action == "status" else form_class(request.POST)
    if not form.is_valid():
        return render_invalid(request, event, period, action, form)
    try:
        assess_report(request, report, action, form.cleaned_data)
    except ValidationError as error:
        if isinstance(error, RevisionConflict):
            response = show_conflict(request, form, error)
            if response is not None:
                return response
        else:
            field = "reason" if getattr(error, "code", None) == "status_reason" else "deadline" if action == "deadline" else None
            form.add_error(field, error)
        return render_invalid(request, event, period, action, form)
    messages.success(request, _("Изменения сохранены."))
    return redirect(report_url(request, event, period, "review"))


@role_required(Role.DSK)
@require_safe
def review(request):
    form = ReviewFilterForm(request.GET)
    form.is_valid()
    page = paginate(request, review_queue(request.user, form.cleaned_data))
    total = review_queue(request.user, {}).count() if any(form.cleaned_data.values()) else page.paginator.count
    return render(request, "review/index.html", {"form": form, "page": page, "total": total})
