from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_safe

from apps.core.authz import authorize
from apps.core.revisions import RevisionConflict, show_conflict
from apps.plan.edit_views import event_scope
from apps.plan.navigation import card_origin, card_url

from .card import selected_period
from .files import AttachmentStorage
from .forms import AttachmentDeleteForm
from .models import Attachment
from .permissions import can_delete_attachment, can_view_attachment, is_report_editor


def get_attachment(event, attachment_id):
    return get_object_or_404(Attachment.objects.select_related("event_report__reporting_period", "event_report__event"),
                             pk=attachment_id, event_report__event=event, deleted_at__isnull=True)


@event_scope
@require_safe
def download(request, event, attachment_id):
    attachment = get_attachment(event, attachment_id)
    authorize(request.user, can_view_attachment, attachment)
    return AttachmentStorage.download(attachment, request.user)


def document_url(request, attachment):
    report = attachment.event_report
    period_id = selected_period(request).pk if request.GET.get("period") else report.reporting_period_id
    tab = "report" if request.GET.get("source") == "report" else "documents"
    return card_url(report.event_id, period_id, tab=tab, origin=card_origin(request))


@event_scope
@require_safe
def confirm_attachment_delete(request, event, attachment_id):
    attachment = get_attachment(event, attachment_id)
    authorize(request.user, can_delete_attachment, attachment)
    form = AttachmentDeleteForm(revision=attachment.event_report.revision)
    return render_confirmation(request, event, attachment, form)


def render_confirmation(request, event, attachment, form):
    return render(request, "reports/confirm_delete.html", {
        "event": event, "attachment": attachment, "cancel_url": document_url(request, attachment), "form": form,
        "origin": card_origin(request),
    })


@event_scope
@require_POST
def delete_attachment(request, event, attachment_id):
    attachment = get_attachment(event, attachment_id)
    authorize(request.user, is_report_editor, event)
    redirect_url = document_url(request, attachment)
    form = AttachmentDeleteForm(request.POST)
    if not form.is_valid():
        return render_confirmation(request, event, attachment, form)
    try:
        AttachmentStorage.delete(
            attachment, request.user, request=request, expected_revision=form.cleaned_data["revision"],
        )
    except RevisionConflict as error:
        return show_conflict(request, form, error) or render_confirmation(request, event, attachment, form)
    messages.success(request, _("Документ удалён."))
    return redirect(redirect_url)
