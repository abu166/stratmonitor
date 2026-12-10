from datetime import UTC, date, datetime

from django.core import mail
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.core.enums import AuditAction, ExecutionStatus, JobStatus, ReportState, Role
from apps.core.jobs import Job
from apps.core.tests.factories import make_assignee, make_department, make_event, make_observer, make_period, make_user
from apps.notifications.models import Notification
from apps.reports.deadlines import DeadlineResolver
from apps.reports.workflow import ReportWorkflow, WorkflowError


class ReportWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        department = make_department()
        cls.staff = make_user(department=department)
        cls.head = make_user(role=Role.DEPT_HEAD, department=department)
        cls.other_staff = make_user(department=department)
        cls.observer = make_user(mail_optional=False)
        cls.event = make_event()
        cls.dsk = cls.event.created_by
        cls.other_dsk = make_user(role=Role.DSK)
        make_assignee(cls.event, department, responsible_user=cls.staff)
        make_observer(cls.event, cls.observer)
        cls.period = make_period()
        cls.deadline = datetime(2026, 9, 30, 18, 59, tzinfo=UTC)

    def setUp(self):
        self.workflow = ReportWorkflow(self.staff, now=lambda: self.deadline)
        self.reviewer = ReportWorkflow(self.dsk, now=lambda: self.deadline)
        self.report = self.workflow.get_or_create(self.event, self.period)

    def test_workflow_rework_and_status_change(self):
        self.assertEqual(self.report.pk, self.workflow.get_or_create(self.event, self.period).pk)
        draft = self.workflow.save_draft(self.report, actual_binary=False, executor_comment="Ход работы")
        self.assertFalse(draft.actual_binary)
        self.assertEqual(draft.state, ReportState.DRAFT)
        with self.captureOnCommitCallbacks(execute=True):
            submitted = self.workflow.submit(draft)
            returned = self.reviewer.return_for_rework(submitted, "Нужны подтверждения")
            revised = self.workflow.save_draft(returned, actual_binary=True)
            self.assertEqual(revised.state, ReportState.RETURNED)
            self.workflow.submit(revised)
            accepted = self.reviewer.assign_status(revised, ExecutionStatus.DONE)
            changed = self.reviewer.assign_status(accepted, ExecutionStatus.PARTIAL, comment="Выполнено частично", reason="Уточнение")
            reopened = self.reviewer.reopen(changed)
        self.assertEqual(submitted.submitted_by, self.staff)
        self.assertEqual(submitted.submitted_at, self.deadline)
        self.assertFalse(submitted.submitted_late)
        self.assertEqual(returned.return_comment, "Нужны подтверждения")
        self.assertEqual(returned.returned_at, self.deadline)
        self.assertEqual(accepted.state, ReportState.ACCEPTED)
        self.assertEqual(changed.status_set_by, self.dsk)
        self.assertEqual(reopened.state, ReportState.DRAFT)
        history = changed.status_history.first()
        self.assertEqual((history.from_status, history.to_status, history.comment, history.reason),
                         (ExecutionStatus.DONE, ExecutionStatus.PARTIAL, "Выполнено частично", "Уточнение"))
        self.assertEqual(changed.status_history.count(), 2)
        self.assertEqual(self.event.messages.filter(user__isnull=True).count(), 5)
        self.assertTrue(AuditLog.objects.filter(action=AuditAction.REPORT_REOPENED, user=self.dsk).exists())
        self.assertTrue(AuditLog.objects.filter(action=AuditAction.STATUS_ASSIGNED, changes__reason="Уточнение").exists())
        self.assertCountEqual(Notification.objects.filter(kind="StatusAssigned", event=self.event)
                              .order_by().values_list("user_id", flat=True).distinct(), [self.staff.pk, self.head.pk, self.observer.pk])
        self.assertCountEqual(Notification.objects.filter(kind="ReportReturned", event=self.event)
                              .values_list("user_id", flat=True), [self.staff.pk, self.head.pk])
        self.assertCountEqual(Notification.objects.filter(kind="ReportSubmitted", event=self.event)
                              .order_by().values_list("user_id", flat=True).distinct(), [self.dsk.pk, self.other_dsk.pk])
        self.assertEqual(len(mail.outbox), 10)
        self.assertNotIn(self.observer.email, [message.to[0] for message in mail.outbox])
        self.assertEqual(Job.objects.filter(status=JobStatus.DONE).count(), len(mail.outbox))

    def test_invalid_transitions_and_comments(self):
        for action in (
            lambda: self.reviewer.return_for_rework(self.report, "Причина"),
            lambda: self.reviewer.assign_status(self.report, ExecutionStatus.DONE),
            lambda: self.reviewer.reopen(self.report),
        ):
            with self.assertRaises(WorkflowError):
                action()
        submitted = self.workflow.submit(self.report)
        for action in (
            lambda: self.workflow.submit(submitted),
            lambda: self.workflow.save_draft(submitted),
            lambda: self.reviewer.reopen(submitted),
            lambda: self.reviewer.return_for_rework(submitted, " "),
            lambda: self.reviewer.assign_status(submitted, ExecutionStatus.PARTIAL, comment="  "),
            lambda: self.reviewer.assign_status(submitted, ExecutionStatus.NOT_DONE),
            lambda: self.reviewer.assign_status(submitted, "unexpected"),
        ):
            with self.assertRaises(WorkflowError):
                action()
        with self.assertRaises(PermissionDenied):
            self.workflow.assign_status(submitted, ExecutionStatus.DONE)
        accepted = self.reviewer.assign_status(submitted, ExecutionStatus.DONE)
        with self.assertRaises(WorkflowError):
            self.reviewer.assign_status(accepted, ExecutionStatus.IN_PROGRESS, reason=" ")
        with self.assertRaises(WorkflowError):
            self.reviewer.assign_status(accepted, ExecutionStatus.DONE)
        self.assertEqual(accepted.status_history.count(), 1)

    def test_effective_deadline_and_late_at_almaty_midnight(self):
        self.assertEqual(DeadlineResolver.current_period(date(2026, 9, 30)), self.period)
        self.assertIsNone(DeadlineResolver.current_period(date(2026, 10, 1)))
        self.assertEqual(DeadlineResolver.effective_deadline(self.period, self.report), date(2026, 9, 30))
        after_midnight = datetime(2026, 9, 30, 19, tzinfo=UTC)
        self.assertTrue(DeadlineResolver.is_late(self.report, after_midnight))
        with self.captureOnCommitCallbacks(execute=True):
            extended = self.reviewer.change_deadline(self.report, date(2026, 10, 1))
        self.assertEqual(DeadlineResolver.effective_deadline(self.period, extended), date(2026, 10, 1))
        self.assertFalse(DeadlineResolver.is_late(extended, after_midnight))
        self.assertEqual(Notification.objects.filter(kind="DeadlineChanged").count(), 2)
        self.reviewer.change_deadline(extended, None)
        late = ReportWorkflow(self.staff, now=lambda: after_midnight).submit(extended)
        self.assertTrue(late.submitted_late)

    def test_submission_window_and_closed_period_use_fresh_data(self):
        early = ReportWorkflow(self.staff, now=lambda: datetime(2026, 8, 1, tzinfo=UTC))
        with self.assertRaisesMessage(WorkflowError, "ещё не начался"):
            early.submit(self.report)
        self.period.closed_at = timezone.now()
        self.period.save(update_fields=["closed_at"])
        with self.assertRaisesMessage(WorkflowError, "период закрыт"):
            self.workflow.submit(self.report)
        self.report.refresh_from_db()
        self.assertEqual(self.report.state, ReportState.DRAFT)
        self.assertIsNone(self.report.submitted_at)

    def test_status_audit_keeps_same_comment_and_empty_or_changed_reason(self):
        report = self.workflow.submit(self.report)
        report = self.reviewer.assign_status(report, ExecutionStatus.PARTIAL, comment="Учтено")
        self.reviewer.assign_status(report, ExecutionStatus.DONE, comment="Учтено", reason="Уточнено")
        rows = list(AuditLog.objects.filter(action=AuditAction.STATUS_ASSIGNED, subject_id=str(report.pk)).order_by("pk"))
        self.assertEqual(
            [{key: row.changes[key] for key in ("from_status", "to_status", "comment", "reason")} for row in rows],
            [
                {"from_status": None, "to_status": ExecutionStatus.PARTIAL, "comment": "Учтено", "reason": ""},
                {"from_status": ExecutionStatus.PARTIAL, "to_status": ExecutionStatus.DONE,
                 "comment": "Учтено", "reason": "Уточнено"},
            ],
        )
