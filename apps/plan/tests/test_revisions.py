from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.core.enums import Role
from apps.core.tests.factories import make_assignee, make_department, make_event, make_user
from apps.plan.services import save_observers
from apps.core.tests.state import STALE_REVISION


class EventRevisionTests(TestCase):
    def test_reassignment_invalidates_event_edit_and_observer_edit_invalidates_archive(self):
        actor = make_user(role=Role.DSK)
        department = make_department()
        head = make_user(role=Role.DEPT_HEAD, department=department)
        staff = make_user(department=department)
        replacement = make_user(department=department)
        event = make_event(created_by=actor)
        assignment = make_assignee(event, department, responsible_user=staff)
        edit = reverse("plan:edit", args=[event.pk])
        self.client.force_login(actor)
        revision = self.client.get(edit).context["form"]["revision"].value()

        self.client.force_login(head)
        reassign = reverse("plan:responsible", args=[event.pk, assignment.pk])
        reassign_revision = self.client.get(reassign).context["form"]["revision"].value()
        self.assertEqual(self.client.post(reassign, {
            "revision": reassign_revision, "responsible_user": replacement.pk,
        }).status_code, 302)
        self.assertContains(self.client.post(reassign, {
            "revision": reassign_revision, "responsible_user": staff.pk,
        }), STALE_REVISION)

        self.client.force_login(actor)
        self.assertContains(self.client.post(edit, {
            "revision": revision, "direction": event.direction_id, "code": event.code,
            "title": event.title, "target_type": event.target_type, "target_year": event.target_year,
            "deadline": event.deadline, "assignments-TOTAL_FORMS": 1, "assignments-INITIAL_FORMS": 1,
            "assignments-0-department": department.pk, "assignments-0-responsible_user": staff.pk,
            "assignments-0-is_lead": "on",
        }), STALE_REVISION)
        assignment.refresh_from_db()
        self.assertEqual(assignment.responsible_user_id, replacement.pk)

        archive = reverse("plan:delete", args=[event.pk])
        archive_revision = self.client.get(archive).context["form"]["revision"].value()
        observer = make_user()
        request = RequestFactory().post(edit)
        request.user = actor
        save_observers(request, event, [observer])
        self.assertContains(self.client.post(archive, {"revision": archive_revision}), STALE_REVISION)
        event.refresh_from_db()
        self.assertIsNone(event.deleted_at)
        self.assertTrue(event.observers.filter(user=observer).exists())
