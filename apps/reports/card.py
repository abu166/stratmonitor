from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404

from apps.core.enums import ReportState
from apps.analytics.progress import ProgressCalculator

from .deadlines import DeadlineResolver
from .forms import DeadlineForm, ReportDraftForm, ReturnForm, StatusForm
from .models import Attachment, EventReport, ReportingPeriod, ReportStatusHistory
from .permissions import can_edit_report, can_set_status, can_submit_report


def report_for(event, period):
    return event.reports.filter(reporting_period=period).first() or EventReport(event=event, reporting_period=period)


def selected_period(request):
    raw = request.GET.get("period")
    if raw:
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 19 or int(raw) > 2**63 - 1:
            raise Http404
        return get_object_or_404(ReportingPeriod, pk=raw)
    return DeadlineResolver.current_period()


def report_context(user, event, period, forms):
    context = {"periods": ReportingPeriod.objects.all(), "period": period}
    if period is None:
        return context
    report = report_for(event, period)
    editable = can_edit_report(user, report)
    context.update(
        report=report, submitted_late=DeadlineResolver.was_submitted_late(report),
        deadline=DeadlineResolver.effective_deadline(period, report),
        progress=ProgressCalculator.percent(event, report), editable=editable,
        submittable=editable and can_submit_report(user, report),
    )
    if editable:
        context["draft_form"] = forms.get("draft") or ReportDraftForm(report=report)
    if can_set_status(user, report):
        context.update(
            review_panel=True,
            status_form=(forms.get("status") or StatusForm(report=report)) if report.state in {
                ReportState.SUBMITTED, ReportState.ACCEPTED,
            } else None,
            return_form=(forms.get("return") or ReturnForm()) if report.state == ReportState.SUBMITTED else None,
            can_reopen=report.state == ReportState.ACCEPTED and not period.closed_at,
            deadline_form=forms.get("deadline") or DeadlineForm(initial={"deadline": report.deadline_override}),
        )
    return context


def period_history(event):
    return ReportingPeriod.objects.prefetch_related(Prefetch("reports", queryset=event.reports.prefetch_related(
        Prefetch("status_history", queryset=ReportStatusHistory.objects.select_related("user")),
    ), to_attr="event_reports"))


def evidence_groups(user, event):
    files = Attachment.objects.filter(deleted_at__isnull=True).select_related("uploaded_by").order_by(
        "original_name", "-version",
    )
    reports = event.reports.select_related("reporting_period").prefetch_related(
        Prefetch("attachments", queryset=files, to_attr="evidence"),
    ).order_by("-reporting_period__year", "-reporting_period__half")
    return [(report, can_edit_report(user, report)) for report in reports if report.evidence]
