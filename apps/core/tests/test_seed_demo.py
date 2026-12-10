from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Department, User
from apps.calendar_app.models import PersonalEvent
from apps.chat.models import EventMessage
from apps.core.enums import ExecutionStatus, Half, ReportState, Role
from apps.core.tests.factories import make_event
from apps.notifications.models import Notification
from apps.plan.models import Direction, Event
from apps.reports.models import Attachment, EventReport, ReportingPeriod


class SeedDemoTests(TestCase):
    def setUp(self):
        self.storage = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=self.storage))

    @override_settings(DEBUG=False)
    def test_requires_debug_or_force(self):
        with self.assertRaises(CommandError):
            call_command("seed_demo", stdout=StringIO())
        self.assertFalse(User.objects.exists())
        output = StringIO()
        call_command("seed_demo", force=True, stdout=output)
        self.assertIn("dsk@stratmonitor.test / Password123", output.getvalue())

    @override_settings(DEBUG=True)
    @patch("django.utils.timezone.now", return_value=datetime(2026, 12, 10, 8, tzinfo=UTC))
    def test_reset_restores_demo_events_without_touching_other_data(self, _now):
        other = make_event()
        call_command("seed_demo", reset=True, stdout=StringIO())
        lead = Event.objects.get(code="1.1.1")
        lead.title = "Изменили заголовок"
        lead.save()
        future = EventReport.objects.filter(reporting_period__year=2027)
        legacy = future.first()
        legacy.state = ReportState.ACCEPTED
        legacy.executor_comment = "Демонстрационный отчёт о выполнении мероприятия."
        legacy.execution_status = ExecutionStatus.DONE
        legacy.submitted_at = legacy.status_set_at = datetime(2027, 9, 30, 6, tzinfo=UTC)
        legacy.save()
        call_command("seed_demo", reset=True, stdout=StringIO())
        lead.refresh_from_db()
        self.assertEqual(lead.title, "Обновить образовательные программы")
        self.assertEqual(Event.objects.exclude(pk=other.pk).count(), 40)
        self.assertEqual(ReportingPeriod.objects.count(), 4)
        self.assertEqual(Department.objects.count(), 12)
        self.assertEqual(Direction.objects.filter(strategic_plan=lead.strategic_plan).count(), 5)
        self.assertTrue(User.objects.get(email="rector@stratmonitor.test").check_password("Password123"))
        self.assertCountEqual(User.objects.values_list("role", flat=True).distinct().order_by(), Role.values)
        started = EventReport.objects.filter(reporting_period__starts_on__lte=timezone.localdate())
        self.assertCountEqual(started.values_list("state", flat=True).distinct(), ReportState.values)
        self.assertCountEqual(
            started.exclude(execution_status__isnull=True).values_list("execution_status", flat=True).distinct(),
            ExecutionStatus.values,
        )
        self.assertTrue(started.filter(reporting_period__half=Half.SECOND, submitted_at=timezone.now()).exists())
        self.assertEqual(future.count(), 20)
        for report in future:
            self.assertEqual(report.state, ReportState.DRAFT)
            self.assertEqual(report.executor_comment, "")
            for field in ("actual_value", "actual_binary", "submitted_at", "returned_at", "status_set_at",
                          "submitted_by_id", "execution_status", "status_set_by_id"):
                self.assertIsNone(getattr(report, field), field)
        for field in ("created_at", "updated_at", "submitted_at", "returned_at", "status_set_at"):
            self.assertFalse(EventReport.objects.filter(**{f"{field}__gt": timezone.now()}).exists(), field)
        self.assertEqual(Attachment.objects.count(), 5)
        self.assertTrue(all((self.storage / item.path).read_bytes().startswith(b"%PDF-") for item in Attachment.objects.all()))
        self.assertTrue(EventMessage.objects.filter(user__isnull=False).exists())
        self.assertEqual(PersonalEvent.objects.count(), 3)
        self.assertTrue(Notification.objects.exists())

    @override_settings(DEBUG=True)
    @patch("django.utils.timezone.now", return_value=datetime(2026, 9, 30, 19, tzinfo=UTC))
    def test_started_period_before_submission_opens_has_populated_drafts(self, _now):
        call_command("seed_demo", stdout=StringIO())
        reports = EventReport.objects.filter(reporting_period__year=2026, reporting_period__half=Half.SECOND)
        self.assertEqual(reports.count(), 5)
        self.assertFalse(reports.exclude(state=ReportState.DRAFT, submitted_at=None).exists())
        self.assertFalse(reports.filter(actual_value=None, actual_binary=None).exists())
