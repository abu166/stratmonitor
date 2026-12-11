from itertools import groupby
from operator import attrgetter

from django.conf import settings
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404

from apps.core.enums import ReportState
from apps.core.pagination import paginate
from apps.analytics.progress import ProgressCalculator

from .deadlines import DeadlineResolver
from .forms import DeadlineForm, ReopenForm, ReportDraftForm, ReturnForm, StatusForm
from .models import Attachment, EventReport, ReportingPeriod, ReportStatusHistory
from .obligations import OUTSTANDING_STATES
from .permissions import can_set_status, report_is_editable


def report_for(event, period):
    report = event.reports.select_related("submitted_by", "reporting_period").filter(
        reporting_period=period,
    ).first()
    return report or EventReport(event=event, reporting_period=period)


def selected_period(request):
    raw = request.GET.get("period")
    if raw:
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 19 or int(raw) > 2**63 - 1:
            raise Http404
        return get_object_or_404(ReportingPeriod, pk=raw)
    return DeadlineResolver.current_period()


def report_context(user, event, period, forms, *, can_edit_event):
    context = {"periods": ReportingPeriod.objects.all(), "period": period}
    if period is None:
        return context
    report = report_for(event, period)
    revision = report.revision if report.pk else 0
    editable = can_edit_event and report_is_editable(report)
    context.update(
        report=report, submitted_late=DeadlineResolver.submission_timing(report).late,
        deadline=DeadlineResolver.effective_deadline(period, report),
        awaiting_submission=report.state in OUTSTANDING_STATES and not period.closed_at,
        show_submission_timing=bool(report.submitted_at and report.state not in OUTSTANDING_STATES),
        progress=ProgressCalculator.percent(event, report), editable=editable,
        submittable=editable and DeadlineResolver.submissions_open(period),
        report_attachments=report.attachments.filter(deleted_at__isnull=True).select_related(
            "uploaded_by",
        ).order_by("original_name", "-version") if report.pk else (),
        conflict_values=getattr(forms.get("draft"), "conflict_values", None),
    )
    if editable:
        context["upload_budget"] = {
            "bytes": settings.STRATMONITOR["upload_total_mb"] * 1024**2,
            "files": settings.DATA_UPLOAD_MAX_NUMBER_FILES,
        }
    if editable:
        context["draft_form"] = forms.get("draft") or ReportDraftForm(report=report)
    if can_set_status(user, report, event_is_visible=True):
        context.update(
            review_panel=True,
            status_form=forms.get("status") or (StatusForm(report=report) if report.state in {
                ReportState.SUBMITTED, ReportState.ACCEPTED,
            } else None),
            return_form=forms.get("return") or (ReturnForm(revision=revision) if report.state == ReportState.SUBMITTED else None),
            reopen_form=forms.get("reopen") or (ReopenForm(revision=revision) if report.state == ReportState.ACCEPTED
                                                 and not period.closed_at else None),
            deadline_form=forms.get("deadline") or DeadlineForm(revision=revision, initial={"deadline": report.deadline_override}),
        )
    bound_forms = (context.get(key) for key in ("draft_form", "status_form", "return_form", "reopen_form", "deadline_form"))
    shown = {id(form) for form in bound_forms if form is not None}
    context["report_errors"] = [error for form in forms.values() if id(form) not in shown
                                for errors in form.errors.values() for error in errors]
    return context


def period_history(event):
    return ReportingPeriod.objects.prefetch_related(Prefetch("reports", queryset=event.reports.prefetch_related(
        Prefetch("status_history", queryset=ReportStatusHistory.objects.select_related("user")),
    ), to_attr="event_reports"))


def documents_context(request, event, period, *, can_edit_event):
    report = report_for(event, period) if period is not None else None
    files = Attachment.objects.filter(event_report=report, deleted_at__isnull=True) if report and report.pk else Attachment.objects.none()
    page = paginate(request, files.order_by("original_name").values_list("original_name", flat=True).distinct())
    versions = files.filter(original_name__in=list(page)).select_related("uploaded_by").order_by(
        "original_name", "-version", "-pk",
    )
    return {
        "period": period, "periods": ReportingPeriod.objects.all(), "page": page,
        "can_delete": bool(report and can_edit_event and report_is_editable(report)),
        "chains": [list(chain) for _, chain in groupby(versions, key=attrgetter("original_name"))],
    }
