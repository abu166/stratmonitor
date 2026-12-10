from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from apps.accounts.models import Department, User
from apps.core.enums import Role
from apps.plan.models import Direction, Event
from apps.reports.models import ReportingPeriod


class SeedDemoTests(TestCase):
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
