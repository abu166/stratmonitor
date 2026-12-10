from django.test import TestCase
from django.urls import reverse

from apps.core.enums import Role
from apps.core.tests.factories import make_direction, make_event, make_plan, make_user
from apps.plan.models import Direction, StrategicPlan


class PlanManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dsk = make_user(role=Role.DSK)

    def setUp(self):
        self.client.force_login(self.dsk)

    def test_plan_and_direction_crud(self):
        plan_data = {
            "title": "План развития исследовательского университета",
            "year_from": 2025, "year_to": 2029, "approval_ref": "27-Р",
            "approved_at": "2025-02-28", "is_active": "on",
        }
        self.assertContains(self.client.get(reverse("plan:plans_create")), "Начальный год")
        self.assertRedirects(self.client.post(reverse("plan:plans_create"), plan_data), reverse("plan:plans"))
        plan = StrategicPlan.objects.get(approval_ref="27-Р")
        self.assertContains(self.client.get(reverse("plan:plans")), plan.title)
        self.assertRedirects(self.client.post(reverse("plan:plans_edit", args=[plan.pk]),
                                             plan_data | {"year_to": 2030}), reverse("plan:plans"))
        plan.refresh_from_db()
        self.assertEqual(plan.year_to, 2030)
        data = {"strategic_plan": plan.pk, "number": 1, "title": "Доступное образование", "color": "#2E75B6"}
        self.assertContains(self.client.get(reverse("plan:directions_create")), "Стратегический план")
        self.assertRedirects(self.client.post(reverse("plan:directions_create"), data), reverse("plan:directions"))
        direction = Direction.objects.get(strategic_plan=plan)
        self.assertContains(self.client.get(reverse("plan:directions")), data["title"])
        self.assertRedirects(self.client.post(reverse("plan:directions_edit", args=[direction.pk]),
                                             data | {"number": 5}), reverse("plan:directions"))
        direction.refresh_from_db()
        self.assertEqual(direction.number, 5)
        self.assertRedirects(self.client.post(reverse("plan:directions_delete", args=[direction.pk])), reverse("plan:directions"))
        self.assertFalse(Direction.objects.filter(pk=direction.pk).exists())
        self.assertRedirects(self.client.post(reverse("plan:plans_delete", args=[plan.pk])), reverse("plan:plans"))

        self.assertFalse(StrategicPlan.objects.filter(pk=plan.pk).exists())

    def test_direction_with_events_cannot_move_between_plans(self):
        direction = make_direction()
        event = make_event(direction=direction)
        target = make_plan()
        response = self.client.post(reverse("plan:directions_edit", args=[direction.pk]), {
            "strategic_plan": target.pk, "number": 1, "title": direction.title, "color": direction.color,
        })
        self.assertContains(response, "Направление с мероприятиями нельзя перенести в другой план.")
        event.refresh_from_db()
        direction.refresh_from_db()
        self.assertNotEqual(direction.strategic_plan_id, target.pk)
        self.assertEqual(event.strategic_plan_id, direction.strategic_plan_id)

    def test_event_plan_is_rederived_when_direction_changes(self):
        event = make_event()
        direction = make_direction()
        event.direction = direction
        event.save(update_fields=["direction"])
        event.refresh_from_db()
        self.assertEqual(event.strategic_plan_id, direction.strategic_plan_id)
