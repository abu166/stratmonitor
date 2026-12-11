from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase

from apps.core.enums import Role, TargetType
from apps.core.tests.factories import make_assignee, make_current_period, make_department, make_event, make_report, make_user
from apps.imports.preview import RowValues
from apps.plan.forms import AssignmentForm, EventForm, ResponsibleForm
from apps.plan.services import save_assignments
from apps.reports.forms import ReportDraftForm
from apps.reports.workflow import ReportWorkflow


class PlanWriteIntegrityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dsk = make_user(role=Role.DSK)
        cls.period = make_current_period()

    def setUp(self):
        self.request = RequestFactory().post("/events/")
        self.request.user = self.dsk

    def event_data(self, event, **updates):
        return {
            "direction": event.direction_id, "code": event.code, "title": event.title,
            "target_type": event.target_type, "target_value": event.target_value,
            "target_year": event.target_year, "deadline": event.deadline, "revision": event.revision, **updates,
        }

    def test_target_type_is_frozen_even_if_the_recorded_actual_is_false(self):
        event = make_event()
        make_report(event, self.period, actual_binary=False)
        form = EventForm(self.event_data(event, target_type=TargetType.AMOUNT, target_value="10"), instance=event)
        self.assertIn("Тип цели нельзя изменить", form.errors["target_type"][0])
        event.target_type = TargetType.AMOUNT
        with self.assertRaisesMessage(ValidationError, "Тип цели нельзя изменить"):
            event.save(update_fields=["target_type"])
        event.refresh_from_db()
        self.assertEqual(event.target_type, TargetType.BINARY)

    def test_decimal_boundary_for_event_form_report_form_workflow_and_import(self):
        exact, excessive = Decimal("9999999999999.99"), Decimal("10000000000000000.01")
        event = make_event(target_type=TargetType.AMOUNT, target_value=exact)
        report = make_report(event, self.period)
        report = ReportWorkflow(self.dsk).save_draft(report, actual_value=exact)
        event.refresh_from_db()
        report.refresh_from_db()
        self.assertEqual((event.target_value, report.actual_value), (exact, exact))
        largest = Decimal("9999999999999999.99")
        self.assertTrue(EventForm(self.event_data(event, target_value=largest), instance=event).is_valid())
        self.assertTrue(ReportDraftForm({"actual_value": largest, "revision": report.revision}, report=report).is_valid())
        self.assertTrue(RowValues({"code": "A", "target": str(largest)}).is_valid())
        self.assertIn("target_value", EventForm(self.event_data(event, target_value=excessive), instance=event).errors)
        self.assertIn("actual_value", ReportDraftForm({"actual_value": excessive}, report=report).errors)
        self.assertIn("target", RowValues({"code": "A", "target": str(excessive)}).errors)
        with self.assertRaises(ValidationError):
            ReportWorkflow(self.dsk).save_draft(report, actual_value=excessive)

    def test_inactive_assignments_are_only_allowed_when_preserved(self):
        event = make_event()
        department = make_department()
        staff = make_user(department=department)
        official = make_user(role=Role.OFFICIAL)
        row = make_assignee(event, department, responsible_user=staff)
        make_assignee(event, official)
        staff.is_active = official.is_active = False
        staff.save(update_fields=["is_active"])
        official.save(update_fields=["is_active"])
        another = make_event()
        new_row = make_assignee(another, department)
        staff_data = {"department": department, "official": None, "responsible_user": staff, "is_lead": True}
        official_data = {"department": None, "official": official, "responsible_user": None, "is_lead": True}
        self.assertIn("official", AssignmentForm({"official": official.pk}).errors)
        self.assertTrue(AssignmentForm({"official": official.pk}, initial={"official": official.pk}).is_valid())
        self.assertIn("responsible_user", ResponsibleForm({"responsible_user": staff.pk}, instance=new_row).errors)
        self.assertTrue(ResponsibleForm({"responsible_user": staff.pk, "revision": event.revision}, instance=row).is_valid())
        with self.assertRaisesMessage(ValidationError, "действующего сотрудника"):
            save_assignments(self.request, another, [staff_data])
        with self.assertRaisesMessage(ValidationError, "действующее должностное лицо"):
            save_assignments(self.request, another, [official_data])
        save_assignments(self.request, event, [staff_data, official_data | {"is_lead": False}])
        self.assertEqual(event.assignees.count(), 2)

    def test_assignment_service_rejects_missing_lead_without_modifying_existing_rows(self):
        event = make_event()
        department = make_department()
        row = make_assignee(event, department)
        with self.assertRaisesMessage(ValidationError, "ровно одного главного"):
            save_assignments(self.request, event, [{
                "department": department, "official": None, "responsible_user": None, "is_lead": False,
            }])
        row.refresh_from_db()
        self.assertTrue(row.is_lead)

    def test_queryset_update_and_bulk_upsert_cannot_move_events_or_directions(self):
        from apps.core.tests.factories import make_direction
        from apps.plan.models import Direction, Event

        for model, field in ((Direction, "strategic_plan"), (Event, "direction"), (Event, "strategic_plan")):
            for operation in ("update", "upsert"):
                with self.subTest(model=model.__name__, field=field, operation=operation):
                    event = make_event()
                    destination = make_direction()
                    instance = event.direction if model is Direction else event
                    value = destination if field == "direction" else destination.strategic_plan
                    before = list(model.objects.order_by("pk").values())
                    if operation == "update":
                        with self.assertRaises(ValueError):
                            model.objects.filter(pk=instance.pk).update(**{f"{field}_id": value.pk})
                    else:
                        setattr(instance, field, value)
                        with self.assertRaises(ValueError):
                            model.objects.bulk_create([instance], update_conflicts=True,
                                                      update_fields=[field], unique_fields=["pk"])
                    self.assertEqual(list(model.objects.order_by("pk").values()), before)

    def test_bulk_created_events_derive_plan_from_direction(self):
        from apps.core.tests.factories import make_direction
        from apps.plan.models import Event

        existing = make_event()
        other = make_direction()
        row = Event(
            direction=other, strategic_plan=existing.strategic_plan, code=existing.code,
            title="Массовое создание", target_year=existing.target_year, deadline=existing.deadline,
            target_type=existing.target_type, created_by=self.dsk,
        )
        Event.objects.bulk_create([row])
        self.assertEqual(Event.objects.get(pk=row.pk).strategic_plan_id, other.strategic_plan_id)
