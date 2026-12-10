from decimal import Decimal

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.core.enums import ReportState, Role, TargetType
from apps.core.templatetags.ui import ru_number
from apps.core.tests.factories import (
    make_assignee, make_current_period, make_department, make_event, make_report, make_user,
)


class RussianNumberTests(SimpleTestCase):
    def test_grouping_decimal_separator_and_missing_values(self):
        for value, expected in (
            (Decimal("2500000.00"), "2\u202f500\u202f000"),
            (Decimal("72.50"), "72,5"),
            ("-1234.07", "-1\u202f234,07"),
            (Decimal("0.00"), "0"),
            (None, "—"),
        ):
            with self.subTest(value=value):
                self.assertEqual(ru_number(value), expected)


class NumberDisplayTests(TestCase):
    def test_event_targets_actuals_and_progress_render_with_russian_format(self):
        department = make_department()
        head = make_user(role=Role.DEPT_HEAD, department=department)
        dsk = make_user(role=Role.DSK)
        event = make_event(target_type=TargetType.AMOUNT, target_value=Decimal("2500000.00"), unit="тг")
        period = make_current_period()
        make_assignee(event, department)
        make_report(event, period, state=ReportState.SUBMITTED, actual_value=Decimal("1812500.00"))

        self.client.force_login(head)
        for route in ("plan:index", "plan:tasks"):
            self.assertContains(self.client.get(reverse(route)), "2\u202f500\u202f000 тг")
        card = self.client.get(reverse("plan:detail", args=[event.pk]), {"period": period.pk})
        for value in ("2\u202f500\u202f000 тг", "1\u202f812\u202f500 тг", "72,5 %"):
            self.assertContains(card, value)

        self.client.force_login(dsk)
        self.assertContains(self.client.get(reverse("review")), "1\u202f812\u202f500 тг")
