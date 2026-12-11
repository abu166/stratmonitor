from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.enums import JobStatus, ReportState, Role
from apps.core.tests.factories import (
    make_assignee, make_attachment, make_audit, make_current_period, make_department, make_direction, make_event,
    make_export, make_message, make_period, make_personal_event, make_report, make_user,
)
from apps.exports.models import ExportAttachmentSource
from apps.plan.visibility import assignment_types


class RouteQueryBudgetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user(role=Role.DSK)
        cls.department = make_department()
        cls.direction = make_direction()
        cls.period = make_current_period()
        cls.historical = make_period(year=cls.period.year - 1)
        cls.today = timezone.localdate()
        cls.target = make_event(direction=cls.direction, created_by=cls.user, deadline=cls.today)
        make_assignee(cls.target, cls.department)
        cls.report = make_report(cls.target, cls.period, state=ReportState.SUBMITTED, submitted_at=timezone.now())
        cls.export = make_export(
            cls.user, status=JobStatus.DONE, path=f"exports/{cls.user.pk}/test.xlsx", sources_recorded=True,
        )
        cls.export.event_sources.create(event_id=cls.target.pk)

    def add_data(self, rows, *, attachments):
        for _ in range(rows):
            event = make_event(direction=self.direction, created_by=self.user, deadline=self.today)
            make_assignee(event, self.department)
            make_report(event, self.period, state=ReportState.SUBMITTED, submitted_at=timezone.now())
            make_report(event, self.historical)
            make_message(self.target, self.user)
            make_audit(self.user, subject_id=str(event.pk))
            make_personal_event(self.user, starts_at=timezone.now())
        ExportAttachmentSource.objects.bulk_create([
            ExportAttachmentSource(export=self.export, attachment_id=make_attachment(self.report, original_name=f"{uuid4()}.pdf").pk)
            for _ in range(attachments)
        ])

    def test_query_counts_at_two_dataset_sizes(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(self.settings(STORAGE_PRIVATE_ROOT=root))
        path = root / self.export.path
        path.parent.mkdir(parents=True)
        path.write_bytes(b"workbook")
        self.client.force_login(self.user)
        assignment_types()
        close_connection = self.enterContext(patch.object(connection, "close", wraps=connection.close))

        routes = (
            ("dashboard", reverse("home"), {}, 20),
            ("events list", reverse("plan:index"), {}, 15),
            ("event detail", reverse("plan:detail", args=[self.target.pk]), {}, 15),
            ("review queue", reverse("review"), {}, 13),
            ("audit list", reverse("adminpanel:audit"), {}, 10),
            ("export list", reverse("exports"), {}, 13),
            ("export download", reverse("export_download", args=[self.export.pk]), {}, 6),
            ("chat thread", reverse("plan:detail", args=[self.target.pk]), {"tab": "chat"}, 14),
            ("calendar month", reverse("calendar"), {"month": self.today.strftime("%Y-%m")}, 16),
        )
        for size, additional_rows, attachments in (("small", 2, 2), ("large", 55, 520)):
            self.add_data(additional_rows, attachments=attachments)
            for name, url, query, expected in routes:
                with self.subTest(size=size, route=name):
                    with self.assertNumQueries(expected):
                        response = self.client.get(url, query)
                        if response.streaming:
                            # The test client closes streaming responses without ending the test transaction.
                            self.assertEqual(b"".join(response.streaming_content), b"workbook")
                            self.assertTrue(response.closed)
                    close_connection.assert_not_called()
                    self.assertEqual(response.status_code, 200)
