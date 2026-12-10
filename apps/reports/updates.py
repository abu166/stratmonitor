from time import sleep

from django.core.exceptions import ValidationError
from django.db import OperationalError, connection, transaction

from django.utils.translation import gettext as _

from .files import AttachmentStorage
from .workflow import ReportWorkflow


def save_report_update(request, report, data, *, submit):
    workflow = ReportWorkflow(request.user, request=request)
    event, period = report.event, report.reporting_period
    values = data.copy()
    uploads = values.pop("attachments")
    for attempt in range(6):
        try:
            with AttachmentStorage.cleanup_on_error() as paths, transaction.atomic():
                report = workflow.save_draft(workflow.get_or_create(event, period), **values)
                if uploads:
                    AttachmentStorage.store_many(report, uploads, workflow.actor, paths=paths, request=workflow.request)
                return workflow.submit(report) if submit else report
        except OperationalError as error:
            if (connection.vendor != "sqlite" or "locked" not in str(error).lower() or attempt == 5):
                raise
            sleep(0.02 * 2 ** attempt)


@transaction.atomic
def assess_report(request, report, action, values):
    workflow = ReportWorkflow(request.user, request=request)
    if not report.pk:
        if action != "deadline":
            raise ValidationError(_("Сначала заполните отчёт."))
        if values["deadline"] is None:
            return
        report = workflow.get_or_create(report.event, report.reporting_period)
    transition = {
        "status": workflow.assign_status,
        "return": workflow.return_for_rework,
        "reopen": workflow.reopen,
        "deadline": workflow.change_deadline,
    }[action]
    transition(report, **values)
