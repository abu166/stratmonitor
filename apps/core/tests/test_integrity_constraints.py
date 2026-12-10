from django.db import IntegrityError, connection, transaction
from django.test import TestCase

from apps.core.tests.factories import (
    make_audit, make_event, make_export, make_import_batch, make_import_row, make_job, make_period, make_report,
    make_status_history, make_user,
)
from apps.notifications.models import Notification


class DatabaseIntegrityTests(TestCase):
    def test_enum_columns_reject_invalid_database_writes(self):
        report = make_report()
        period = make_period(year=2025)
        cases = (
            (make_user, "role"), (make_event, "target_type"), (make_job, "status"),
            (make_export, "status"), (make_export, "format"), (make_import_batch, "source_type"),
            (make_import_batch, "status"), (make_import_row, "action"), (make_audit, "action"),
            (lambda **values: make_report(event=report.event, period=period, **values), "state"),
            (lambda **values: make_report(event=report.event, period=period, **values), "execution_status"),
            (lambda **values: make_status_history(report, **values), "from_status"),
            (lambda **values: make_status_history(report, **values), "to_status"),
        )
        for factory, field in cases:
            with self.subTest(field=field):
                with self.assertRaisesRegex(IntegrityError, "valid_"), transaction.atomic():
                    factory(**{field: "invalid"})
        self.assertIsNone(report.execution_status)

    def test_deadline_and_queue_indexes_are_installed(self):
        indexes = {
            "events": {"live_event_deadline": ["deadline"]},
            "event_reports": {
                "report_review_queue": ["state", "submitted_at", "id"],
                "report_period_override": ["reporting_period_id", "deadline_override"],
                "report_period_status": ["reporting_period_id", "execution_status"],
            },
            "notifications": {"notification_recent": ["user_id", "created_at", "id"]},
        }
        with connection.cursor() as cursor:
            for table, expected in indexes.items():
                constraints = connection.introspection.get_constraints(cursor, table)
                for name, columns in expected.items():
                    self.assertTrue(constraints[name]["index"])
                    self.assertEqual(constraints[name]["columns"], columns)
        recent = next(index for index in Notification._meta.indexes if index.name == "notification_recent")
        self.assertEqual(recent.fields, ["user", "-created_at", "-id"])
