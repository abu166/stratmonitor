from time import sleep

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, connection, transaction

from django.utils.translation import gettext as _

from apps.core.revisions import check_revision

from .deadlines import DeadlineResolver
from .files import AttachmentStorage
from .workflow import ReportWorkflow, _lock_report_scope


def keep_draft_attachments(request, report, uploads, expected_revision):
    workflow = ReportWorkflow(request.user, request=request)
    with AttachmentStorage.cleanup_on_error() as paths, transaction.atomic():
        event, period, current = _lock_report_scope(report.event_id, report.reporting_period_id)
        workflow.authorize_edit(event)
        check_revision(current, expected_revision)
        error = workflow.editability_error(period, current.state if current else None)
        if error:
            raise PermissionDenied(error)
        current = current or workflow.ensure_report(event, period)
        AttachmentStorage.store_many(current, uploads, workflow.actor, paths=paths, request=request)
        current.refresh_from_db(fields=["revision"])
        return current.revision


def save_report_update(request, report, data, *, submit):
    workflow = ReportWorkflow(request.user, request=request)
    event, period = report.event, report.reporting_period
    values = data.copy()
    uploads = values.pop("attachments")
    expected = values.pop("revision")
    for attempt in range(6):
        try:
            with AttachmentStorage.cleanup_on_error() as paths, transaction.atomic():
                locked_event, locked_period, current = _lock_report_scope(event.pk, period.pk)
                workflow.authorize_edit(locked_event)
                check_revision(current, expected)
                error = workflow.editability_error(locked_period, current.state if current else None)
                if not error and submit and not DeadlineResolver.submissions_open(locked_period):
                    error = _("Приём отчётов за этот период ещё не начался.")
                if error:
                    raise PermissionDenied(error)
                report = workflow.save_draft(current or workflow.ensure_report(locked_event, locked_period), **values)
                if uploads:
                    AttachmentStorage.store_many(report, uploads, workflow.actor, paths=paths, request=workflow.request)
                if submit:
                    return workflow.submit(report)
                if uploads:
                    report.refresh_from_db(fields=["revision"])
                return report
        except OperationalError as error:
            if (connection.vendor != "sqlite" or "locked" not in str(error).lower() or attempt == 5):
                raise
            sleep(0.02 * 2 ** attempt)


@transaction.atomic
def assess_report(request, report, action, values):
    workflow = ReportWorkflow(request.user, request=request)
    values = values.copy()
    event, period, current = _lock_report_scope(report.event_id, report.reporting_period_id)
    report.event = event
    workflow.authorize_review(current or report)
    check_revision(current, values.pop("revision"))
    if current is None:
        if action != "deadline":
            raise ValidationError(_("Сначала заполните отчёт."))
        if values["deadline"] is None:
            return
        current = workflow.ensure_report(event, period)
    transition = {
        "status": workflow.assign_status,
        "return": workflow.return_for_rework,
        "reopen": workflow.reopen,
        "deadline": workflow.change_deadline,
    }[action]
    transition(current, **values)
