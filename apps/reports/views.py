from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_safe

from apps.core.authz import authorize, role_required
from apps.core.enums import Role
from apps.core.pagination import paginate
from apps.core.ratelimit import rate_limit
from apps.plan.edit_views import event_scope

from .card import report_for
from .deadlines import DeadlineResolver
from .files import AttachmentStorage
from .forms import (
    AttachmentDeleteForm, DeadlineForm, ReopenForm, ReportDraftForm, ReportSubmitForm, ReturnForm, ReviewFilterForm,
    StatusForm,
)
from .models import Attachment, ReportingPeriod
from .permissions import can_delete_attachment, can_edit_report, can_set_status, can_submit_report, can_view_attachment
from .queries import review_queue
from .updates import save_report_update
from .workflow import ReportWorkflow


def report_url(event, period, anchor=""):
    query = {"period": period.pk} if period else {}
    return reverse("plan:detail", kwargs={"pk": event.pk}, query=query, fragment=anchor)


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
    authorize(request.user, can_submit_report if submit else can_edit_report, report, message=error)
    return save_report(request, report, submit=submit)


@rate_limit("uploads", 30, 60, cost=lambda request: len(request.FILES.getlist("attachments")))
def save_report(request, report, *, submit):
    event, period = report.event, report.reporting_period
    form_class = ReportSubmitForm if submit else ReportDraftForm
    form = form_class(request.POST, request.FILES, report=report)
    if not form.is_valid():
        return render_invalid(request, event, period, "draft", form)
    workflow = ReportWorkflow(request.user, request=request)
    values = form.cleaned_data.copy()
    uploads = values.pop("attachments")
    try:
        save_report_update(workflow, event, period, values, uploads, submit=submit)
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, _("Отчёт отправлен на проверку.") if submit else _("Отчёт сохранён."))
    return redirect(report_url(event, period))


@event_scope
@role_required(Role.DSK)
@require_POST
def assess(request, event, period_id, *, action):
    period = get_object_or_404(ReportingPeriod, pk=period_id)
    report = report_for(event, period)
    authorize(request.user, can_set_status, report)
    workflow = ReportWorkflow(request.user, request=request)
    forms = {
        "status": (StatusForm, workflow.assign_status),
        "return": (ReturnForm, workflow.return_for_rework),
        "reopen": (ReopenForm, workflow.reopen),
        "deadline": (DeadlineForm, workflow.change_deadline),
    }
    form_class, transition = forms[action]
    form = form_class(request.POST, report=report) if action == "status" else form_class(request.POST)
    if not form.is_valid():
        return render_invalid(request, event, period, action, form)
    try:
        with transaction.atomic():
            if not report.pk:
                if action != "deadline":
                    raise ValidationError(_("Сначала заполните отчёт."))
                if form.cleaned_data["deadline"] is None:
                    return redirect(report_url(event, period, "review"))
                report = workflow.get_or_create(event, period)
            transition(report, **form.cleaned_data)
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, _("Изменения сохранены."))
    return redirect(report_url(event, period, "review"))


def get_attachment(event, attachment_id):
    return get_object_or_404(Attachment.objects.select_related("event_report__reporting_period", "event_report__event"),
                             pk=attachment_id, event_report__event=event, deleted_at__isnull=True)


@event_scope
@require_safe
def download(request, event, attachment_id):
    attachment = get_attachment(event, attachment_id)
    authorize(request.user, can_view_attachment, attachment)
    return AttachmentStorage.download(attachment, request.user)


@event_scope
@require_POST
def delete_attachment(request, event, attachment_id):
    attachment = get_attachment(event, attachment_id)
    authorize(request.user, can_delete_attachment, attachment)
    if AttachmentDeleteForm(request.POST).is_valid():
        AttachmentStorage.delete(attachment, request.user, request=request)
        messages.success(request, _("Документ удалён."))
    return redirect(reverse("plan:detail", kwargs={"pk": event.pk}, query={"tab": "documents"}))


@role_required(Role.DSK)
@require_safe
def review(request):
    form = ReviewFilterForm(request.GET)
    form.is_valid()
    page = paginate(request, review_queue(request.user, form.cleaned_data))
    total = review_queue(request.user, {}).count() if any(form.cleaned_data.values()) else page.paginator.count
    return render(request, "review/index.html", {"form": form, "page": page, "total": total})
