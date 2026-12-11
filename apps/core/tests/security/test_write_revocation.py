from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.accounts.views import profile
from apps.chat.services import post_message
from apps.core.enums import Role
from apps.core.tests.factories import (
    make_assignee, make_attachment, make_current_period, make_department, make_event, make_observer,
    make_report, make_user,
)
from apps.core.tests.state import PLAN_ROWS, REPORT_ROWS, persisted_state
from apps.plan import edit_views
from apps.plan.services import save_observers
from apps.reports.files import AttachmentStorage
from apps.reports.updates import save_report_update


class InFlightWriteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.department = make_department()
        cls.other = make_department()
        cls.staff = make_user(department=cls.department, mail_optional=False)
        cls.head = make_user(role=Role.DEPT_HEAD, department=cls.department)
        cls.dsk = make_user(role=Role.DSK)
        cls.event = make_event()
        cls.assignment = make_assignee(cls.event, cls.department, responsible_user=cls.staff)
        cls.report = make_report(cls.event, make_current_period())

    @staticmethod
    def post(actor, route="accounts:profile", args=None, **data):
        request = RequestFactory().post(reverse(route, args=args), data)
        request.user = actor
        return request

    @staticmethod
    def change_actor(actor, **values):
        current = type(actor).objects.get(pk=actor.pk)
        for key, value in values.items():
            setattr(current, key, value)
        current.save(update_fields=values.keys())

    def test_report_draft_and_submit_reauthorize_a_still_visible_observer(self):
        make_observer(self.event, self.staff)
        self.change_actor(self.staff, department=self.other)
        before = persisted_state(*REPORT_ROWS)
        for submit in (False, True):
            with self.subTest(submit=submit), self.assertRaises(PermissionDenied):
                save_report_update(self.post(self.staff), self.report, {
                    "revision": self.report.revision, "attachments": [], "executor_comment": "Изменение",
                }, submit=submit)
        self.assertEqual(persisted_state(*REPORT_ROWS), before)

    def test_chat_rechecks_visibility_and_participation(self):
        self.change_actor(self.staff, department=self.other)
        before = persisted_state(*REPORT_ROWS)
        with self.assertRaises(Http404):
            post_message(self.event, self.staff, "Изменение")
        self.assertEqual(persisted_state(*REPORT_ROWS), before)
        # The other department is an assignee, so the author can now see the event without chat access.
        make_assignee(self.event, self.other, is_lead=False)
        before = persisted_state(*REPORT_ROWS)
        with self.assertRaises(PermissionDenied):
            post_message(self.event, self.staff, "Изменение")
        self.assertEqual(persisted_state(*REPORT_ROWS), before)

    def test_event_edit_and_observer_changes_recheck_role(self):
        self.change_actor(self.dsk, role=Role.ADMIN)
        before = persisted_state(*PLAN_ROWS)
        request = self.post(self.dsk, "plan:edit", [self.event.pk], **{
            "revision": self.event.revision, "direction": self.event.direction_id, "code": self.event.code,
            "title": "Изменение", "target_type": self.event.target_type, "target_year": self.event.target_year,
            "deadline": self.event.deadline, "assignments-TOTAL_FORMS": 1, "assignments-INITIAL_FORMS": 1,
            "assignments-0-department": self.department.pk, "assignments-0-responsible_user": self.staff.pk,
            "assignments-0-is_lead": "on",
        })
        with self.assertRaises(PermissionDenied):
            edit_views.edit(request, self.event.pk)
        with self.assertRaises(PermissionDenied):
            save_observers(request, self.event, [self.staff])
        self.assertEqual(persisted_state(*PLAN_ROWS), before)

    def test_responsible_change_rechecks_action_for_a_still_visible_head(self):
        make_observer(self.event, self.head)
        self.change_actor(self.head, department=self.other)
        before = persisted_state(*PLAN_ROWS)
        request = self.post(
            self.head, "plan:responsible", [self.event.pk, self.assignment.pk], revision=self.event.revision,
        )
        with self.assertRaises(PermissionDenied):
            edit_views.responsible(request, self.event.pk, self.assignment.pk)
        self.assertEqual(persisted_state(*PLAN_ROWS), before)

    def test_evidence_delete_rechecks_visibility_before_reading_revision(self):
        attachment = make_attachment(self.report)
        self.change_actor(self.staff, department=self.other)
        before = persisted_state(*REPORT_ROWS)
        with self.assertRaises(Http404):
            AttachmentStorage.delete(attachment, self.staff, expected_revision=0)
        self.assertEqual(persisted_state(*REPORT_ROWS), before)

    def test_profile_write_rechecks_active_state(self):
        self.change_actor(self.staff, is_active=False)
        with self.assertRaises(PermissionDenied):
            profile(self.post(self.staff, mail_optional="on", revision=self.staff.revision))
        self.staff.refresh_from_db()
        self.assertFalse(self.staff.mail_optional)
