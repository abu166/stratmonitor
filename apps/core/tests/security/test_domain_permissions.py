from datetime import date

from django.test import TestCase

from apps.calendar_app.permissions import can_delete_personal_event, can_edit_personal_event, can_view_personal_event
from apps.chat.permissions import can_post_message, can_read_chat
from apps.core.enums import ReportState, Role
from apps.core.tests.factories import (
    make_assignee, make_attachment, make_department, make_event, make_export, make_message, make_observer,
    make_period, make_personal_event, make_report, make_user,
)
from apps.exports.permissions import can_export
from apps.reports.workflow import ReportWorkflow
from apps.reports.permissions import (
    can_delete_attachment, can_edit_report, can_set_status, can_submit_report,
    can_view_attachment, can_view_report,
)


class DomainPermissionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        department = make_department()
        cls.head = make_user(role=Role.DEPT_HEAD, department=department)
        cls.responsible = make_user(department=department)
        cls.staff = make_user(department=department)
        cls.outsider = make_user(department=make_department())
        cls.event = make_event()
        cls.dsk = cls.event.created_by
        cls.admin = make_user(role=Role.ADMIN)
        cls.leader = make_user(role=Role.LEADERSHIP)
        cls.observer = make_user()
        cls.official = make_user(role=Role.OFFICIAL)
        make_assignee(cls.event, department, responsible_user=cls.responsible)
        make_assignee(cls.event, cls.official)
        make_observer(cls.event, cls.observer)
        cls.report = make_report(cls.event, make_period(year=2020, submission_opens_on=date(2020, 9, 1)))
        cls.attachment = make_attachment(cls.report)
        cls.message = make_message(cls.event)
        cls.personal = make_personal_event(cls.responsible)

    def test_report_and_evidence_inherit_visibility(self):
        for permission, obj in ((can_view_report, self.report), (can_view_attachment, self.attachment)):
            self.assertFalse(permission(self.outsider, obj))
            for user in (self.head, self.responsible, self.staff, self.admin, self.leader, self.observer, self.official):
                self.assertTrue(permission(user, obj))

    def test_only_editors_can_edit_and_submit_drafts(self):
        for user, allowed in (
            (self.head, True), (self.responsible, True), (self.official, True), (self.dsk, True),
            (self.staff, False), (self.observer, False), (self.admin, False), (self.leader, False),
            (self.outsider, False),
        ):
            for permission in (can_edit_report, can_submit_report):
                with self.subTest(user=user.email, permission=permission.__name__):
                    self.assertIs(permission(user, self.report), allowed)

    def test_submitted_reports_can_be_reviewed_only_by_dsk_and_cannot_be_edited(self):
        report = make_report(self.event, make_period(year=2021), state=ReportState.SUBMITTED)
        attachment = make_attachment(report)
        self.assertFalse(can_edit_report(self.dsk, report))
        self.assertFalse(can_delete_attachment(self.responsible, attachment))
        self.assertFalse(can_set_status(self.admin, report))
        self.assertTrue(can_set_status(self.dsk, report))
        returned = ReportWorkflow(self.dsk).return_for_rework(report, "Уточните результат")
        self.assertEqual(returned.state, ReportState.RETURNED)

    def test_chat_requires_participation_and_admin_cannot_post(self):
        for user in (self.staff, self.outsider, self.admin):
            self.assertFalse(can_read_chat(user, self.message.event))
        for user in (self.head, self.official, self.leader, self.responsible, self.observer, self.dsk):
            self.assertTrue(can_read_chat(user, self.message.event))
            self.assertTrue(can_post_message(user, self.event))
        make_observer(self.event, self.admin)
        self.assertTrue(can_read_chat(self.admin, self.message.event))
        self.assertFalse(can_post_message(self.admin, self.event))

    def test_personal_events_are_owner_only_and_exports_require_owner_and_role(self):
        for permission in (can_view_personal_event, can_edit_personal_event, can_delete_personal_event):
            self.assertTrue(permission(self.responsible, self.personal))
            for user in (self.admin, self.dsk, self.outsider, make_user(is_superuser=True)):
                self.assertFalse(permission(user, self.personal))
        export = make_export(self.dsk)
        self.assertTrue(can_export(self.dsk, export))
        self.assertFalse(can_export(self.leader, export))
        self.assertFalse(can_export(self.admin, make_export(self.admin)))
