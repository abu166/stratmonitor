from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Department, User
from apps.calendar_app.models import PersonalEvent
from apps.chat.models import EventMessage
from apps.core.demo import DIRECTIONS
from apps.core.enums import ExecutionStatus, Half, ReportState, Role
from apps.core.tests.factories import make_event
from apps.notifications.models import Notification
from apps.plan.models import Direction, Event
from apps.plan.recipients import executor_users
from apps.reports.models import Attachment, EventReport, ReportingPeriod


class SeedDemoTests(TestCase):
    def setUp(self):
        self.storage = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=self.storage))

    @override_settings(DEBUG=False)
    @patch("apps.core.demo.DIRECTIONS", DIRECTIONS[:1])
    def test_requires_debug_or_force(self):
        with self.assertRaises(CommandError):
            call_command("seed_demo", stdout=StringIO())
        self.assertFalse(User.objects.exists())
        output = StringIO()
        call_command("seed_demo", force=True, stdout=output)
        self.assertIn("dsk@stratmonitor.test / Password123", output.getvalue())

    @override_settings(DEBUG=False)
    def test_postgres_reset_refuses_force_without_debug(self):
        user = make_event().created_by
        marker = self.storage / "existing.pdf"
        marker.write_bytes(b"%PDF-1.4")
        with (
            patch.object(connection, "vendor", "postgresql"),
            self.assertRaisesMessage(CommandError, "вне SQLite требует DEBUG=True"),
        ):
            call_command("seed_demo", reset=True, force=True, stdout=StringIO())
        self.assertEqual(list(User.objects.values_list("pk", flat=True)), [user.pk])
        self.assertEqual(list(self.storage.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"%PDF-1.4")

    @override_settings(DEBUG=True)
    @patch("apps.core.demo.DIRECTIONS", DIRECTIONS[:1])
    def test_postgres_reset_allowed_in_debug(self):
        with patch.object(connection, "vendor", "postgresql"):
            call_command("seed_demo", reset=True, stdout=StringIO())
        self.assertTrue(User.objects.filter(email="admin@stratmonitor.test").exists())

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
        seeded = (legacy.state, legacy.execution_status, legacy.submitted_at, legacy.status_set_at)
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
        self.assertEqual(set(future.values_list("state", flat=True)), {ReportState.DRAFT})
        self.assertFalse(future.filter(submitted_at__isnull=False).exists())
        for report in started.filter(submitted_at__isnull=False).select_related("event", "submitted_by"):
            self.assertIn(report.submitted_by, executor_users(report.event))
            self.assertNotEqual(report.submitted_by.role, Role.DSK)
        restored = EventReport.objects.get(event_id=legacy.event_id, reporting_period_id=legacy.reporting_period_id)
        self.assertEqual((restored.state, restored.execution_status, restored.submitted_at, restored.status_set_at),
                         seeded)
        for field in ("created_at", "updated_at", "submitted_at", "returned_at", "status_set_at"):
            self.assertFalse(EventReport.objects.filter(**{f"{field}__gt": timezone.now()}).exists(), field)
        self.assertEqual(Attachment.objects.count(), 5)
        self.assertTrue(all((self.storage / item.path).read_bytes().startswith(b"%PDF-") for item in Attachment.objects.all()))
        self.assertTrue(EventMessage.objects.filter(user__isnull=False).exists())
        self.assertEqual(PersonalEvent.objects.count(), 3)
        self.assertTrue(Notification.objects.exists())

    @override_settings(DEBUG=True)
    @patch("django.utils.timezone.now", return_value=datetime(2025, 12, 10, 8, tzinfo=UTC))
    def test_seed_before_first_period_creates_only_drafts(self, _now):
        call_command("seed_demo", stdout=StringIO())
        reports = EventReport.objects.all()
        self.assertEqual(reports.count(), 40)
        self.assertEqual(set(reports.values_list("state", flat=True)), {ReportState.DRAFT})
        self.assertFalse(reports.filter(submitted_at__isnull=False).exists())
        self.assertFalse(reports.filter(execution_status__isnull=False).exists())
        self.assertFalse(reports.filter(actual_value=None, actual_binary=None).exists())
        for field in ("created_at", "updated_at", "submitted_at", "returned_at", "status_set_at"):
            self.assertFalse(reports.filter(**{f"{field}__gt": timezone.now()}).exists(), field)
        for field in ("starts_at", "ends_at", "remind_at"):
            self.assertFalse(PersonalEvent.objects.filter(**{f"{field}__gt": timezone.now()}).exists(), field)
        self.assertTrue(EventMessage.objects.filter(user__isnull=False).exists())
        self.assertFalse(EventMessage.objects.filter(user__isnull=True).exists())
        self.assertEqual(Attachment.objects.count(), 5)
        expected_caption = (b"\xfe\xff" + "ДЕМО ОТЧЁТ".encode("utf-16-be")).hex().upper().encode("ascii")
        for attachment in Attachment.objects.all():
            self.assertIn(b"/ActualText <" + expected_caption + b">", (self.storage / attachment.path).read_bytes())
