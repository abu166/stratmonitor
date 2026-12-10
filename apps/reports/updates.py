from time import sleep

from django.db import OperationalError, connection, transaction

from .files import AttachmentStorage


def save_report_update(workflow, event, period, values, uploads, *, submit):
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
