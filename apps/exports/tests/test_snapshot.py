from concurrent.futures import ThreadPoolExecutor
from threading import Event as Signal
from unittest import skipUnless

from django.db import connection, connections, transaction
from django.test import TransactionTestCase

from apps.core.enums import Role
from apps.core.tests.factories import make_attachment, make_event, make_period, make_report, make_user
from apps.exports.data import ExportData


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL repeatable read")
class ExportSnapshotTests(TransactionTestCase):
    def test_streamed_evidence_uses_same_snapshot_as_report(self):
        user = make_user(role=Role.DSK)
        period = make_period()
        report = make_report(make_event(), period, executor_comment="Черновик")
        attachment_query, write_complete = Signal(), Signal()

        def before_query(execute, sql, params, many, context):
            if 'FROM "attachments"' in sql:
                attachment_query.set()
                if not write_complete.wait(timeout=10):
                    raise AssertionError("Concurrent evidence write did not commit")
            return execute(sql, params, many, context)

        def add_evidence():
            try:
                if not attachment_query.wait(timeout=10):
                    raise AssertionError("Export did not reach the evidence query")
                with transaction.atomic():
                    report.executor_comment = "Новая редакция"
                    report.save(update_fields=["executor_comment", "updated_at"])
                    make_attachment(report)
            finally:
                write_complete.set()
                connections.close_all()

        filters = {"start": period.starts_on.isoformat(), "end": period.ends_on.isoformat()}
        with ThreadPoolExecutor(max_workers=1) as pool:
            updated = pool.submit(add_evidence)
            with connection.execute_wrapper(before_query):
                with ExportData.snapshot(user.pk, filters) as data:
                    reports = list(data.report_rows().iterator(chunk_size=500))
                    self.assertEqual(list(data.evidence()), [])
                    self.assertEqual(len(list(data.event_rows())), 1)
                    self.assertEqual(reports[0].executor_comment, "Черновик")
            updated.result(timeout=15)
        self.assertFalse(connection.in_atomic_block)
        with ExportData.snapshot(user.pk, filters) as data:
            self.assertEqual(data.report_rows().get().executor_comment, "Новая редакция")
            self.assertEqual(len(list(data.evidence())), 1)
