from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from apps.accounts.models import Department, User
from apps.calendar_app.models import PersonalEvent
from apps.chat.models import EventMessage
from apps.core.enums import ExecutionStatus, ReportState, Role
from apps.plan.models import Direction, Event
from apps.notifications.models import Notification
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
    def test_reset_restores_demo_events_without_touching_other_data(self):
        from apps.core.tests.factories import make_event

        other = make_event()
        call_command("seed_demo", reset=True, stdout=StringIO())
        lead = Event.objects.get(code="1.1.1")
        lead.title = "Изменили заголовок"
        lead.save()
        call_command("seed_demo", reset=True, stdout=StringIO())
        lead.refresh_from_db()
        self.assertEqual(lead.title, "Обновить образовательные программы")
        self.assertEqual(Event.objects.exclude(pk=other.pk).count(), 40)
        self.assertEqual(ReportingPeriod.objects.count(), 4)
        self.assertEqual(Department.objects.count(), 12)
        self.assertEqual(Direction.objects.filter(strategic_plan=lead.strategic_plan).count(), 5)
        self.assertTrue(User.objects.get(email="rector@stratmonitor.test").check_password("Password123"))
        self.assertCountEqual(User.objects.values_list("role", flat=True).distinct().order_by(), Role.values)
        self.assertCountEqual(EventReport.objects.values_list("state", flat=True).distinct(), ReportState.values)
        self.assertCountEqual(
            EventReport.objects.exclude(execution_status__isnull=True).values_list("execution_status", flat=True).distinct(),
            ExecutionStatus.values,
        )
        self.assertEqual(Attachment.objects.count(), 5)
        self.assertTrue(all((self.storage / item.path).read_bytes().startswith(b"%PDF-") for item in Attachment.objects.all()))
        self.assertTrue(EventMessage.objects.filter(user__isnull=False).exists())
        self.assertEqual(PersonalEvent.objects.count(), 3)
        self.assertTrue(Notification.objects.exists())
