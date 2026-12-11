from datetime import UTC, date, datetime

from django.core import mail
from unittest.mock import patch
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.chat.models import EventMessage
from apps.core.enums import AuditAction, ExecutionStatus, JobStatus, ReportState, Role
from apps.core.jobs import Job, dispatch
from apps.core.tests.state import REPORT_ROWS, persisted_state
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
        dsk_users = (self.dsk, self.other_dsk)
        editors = (self.staff, self.head)
        status_recipients = (*editors, self.observer)
        draft = self.workflow.save_draft(self.report, actual_binary=False, executor_comment="Ход работы")
        draft.refresh_from_db()
        self.assertEqual((draft.actual_binary, draft.state, draft.executor_comment),
                         (False, ReportState.DRAFT, "Ход работы"))
        submitted = self.assert_transition(
            lambda: self.workflow.submit(draft), "ReportSubmitted", "Отчёт отправлен на проверку.", dsk_users,
        )
        self.assertEqual((submitted.submitted_by, submitted.submitted_at, submitted.submitted_late, submitted.state),
                         (self.staff, self.deadline, False, ReportState.SUBMITTED))
        returned = self.assert_transition(
            lambda: self.reviewer.return_for_rework(submitted, "Нужны подтверждения"),
            "ReportReturned", "Отчёт возвращён на доработку.", editors,
        )
        self.assertEqual((returned.return_comment, returned.returned_at, returned.state),
                         ("Нужны подтверждения", self.deadline, ReportState.RETURNED))
        revised = self.workflow.save_draft(returned, actual_binary=True)
        revised.refresh_from_db()
        self.assertEqual((revised.state, revised.actual_binary), (ReportState.RETURNED, True))
        self.assert_transition(lambda: self.workflow.submit(revised), "ReportSubmitted",
                               "Отчёт отправлен на проверку.", dsk_users)
        accepted = self.assert_transition(
            lambda: self.reviewer.assign_status(revised, ExecutionStatus.DONE),
            "StatusAssigned", "Статус отчёта: ИСПОЛНЕНО.", status_recipients,
        )
        self.assertEqual((accepted.state, accepted.execution_status), (ReportState.ACCEPTED, ExecutionStatus.DONE))
        changed = self.assert_transition(
            lambda: self.reviewer.assign_status(accepted, ExecutionStatus.PARTIAL,
                                                comment="Выполнено частично", reason="Уточнение"),
            "StatusAssigned", "Статус отчёта: ЧАСТИЧНО ИСПОЛНЕНО.", status_recipients,
        )
        self.assertEqual((changed.state, changed.status_set_by, changed.status_set_at),
                         (ReportState.ACCEPTED, self.dsk, self.deadline))
        self.assertEqual(list(changed.status_history.order_by("pk").values_list(
            "from_status", "to_status", "comment", "reason", "user_id",
        )), [
            (None, ExecutionStatus.DONE, "", "", self.dsk.pk),
            (ExecutionStatus.DONE, ExecutionStatus.PARTIAL, "Выполнено частично", "Уточнение", self.dsk.pk),
        ])
        reopened = self.reviewer.reopen(changed)
        reopened.refresh_from_db()
        self.assertEqual(reopened.state, ReportState.DRAFT)
        self.assertEqual(AuditLog.objects.get(action=AuditAction.REPORT_REOPENED).user, self.dsk)

    def assert_transition(self, action, kind, text, recipients):
        jobs_before = set(Job.objects.values_list("pk", flat=True))
        notifications_before = set(Notification.objects.values_list("pk", flat=True))
        messages_before = set(EventMessage.objects.values_list("pk", flat=True))
        mail_count = len(mail.outbox)
        with patch("apps.core.jobs.dispatch", wraps=dispatch) as delivery, self.captureOnCommitCallbacks(execute=True):
            report = action()
            report.refresh_from_db()
            message = EventMessage.objects.exclude(pk__in=messages_before).get()
            body = f"{text} Мероприятие {self.event.code}, {self.period}."
            self.assertEqual((message.event_id, message.user_id, message.body), (self.event.pk, None, body))
            notifications = Notification.objects.exclude(pk__in=notifications_before)
            self.assertCountEqual(list(notifications.values_list("kind", "event_id", "user_id", "text")),
                                  [(kind, self.event.pk, user.pk, body) for user in recipients])
            new_jobs = Job.objects.exclude(pk__in=jobs_before)
            eligible = [user for user in recipients if user.mail_optional is not False]
        self.assertCountEqual(list(new_jobs.values_list("status", flat=True)), [JobStatus.DONE] * len(eligible))
        self.assertCountEqual(
            [(call.args[0].name, call.args[0].payload["user_id"], call.args[0].payload["notification_id"])
             for call in delivery.call_args_list],
            [("send_mail", user_id, notification_id)
             for user_id, notification_id in notifications.filter(user__in=eligible).values_list("user_id", "pk")],
        )
        self.assertCountEqual([message.to for message in mail.outbox[mail_count:]], [[user.email] for user in eligible])
        return report

    def test_invalid_transitions_and_comments(self):
        from apps.core.tests.factories import make_report

        for state, method, arguments, keywords, error in (
            (ReportState.DRAFT, "return_for_rework", ("Причина",), {}, WorkflowError),
            (ReportState.DRAFT, "assign_status", (ExecutionStatus.DONE,), {}, WorkflowError),
            (ReportState.DRAFT, "reopen", (), {}, WorkflowError),
            (ReportState.SUBMITTED, "submit", (), {}, WorkflowError),
            (ReportState.SUBMITTED, "save_draft", (), {}, WorkflowError),
            (ReportState.SUBMITTED, "reopen", (), {}, WorkflowError),
            (ReportState.SUBMITTED, "return_for_rework", (" ",), {}, WorkflowError),
            (ReportState.SUBMITTED, "assign_status", (ExecutionStatus.PARTIAL,), {"comment": " "}, WorkflowError),
            (ReportState.SUBMITTED, "assign_status", (ExecutionStatus.NOT_DONE,), {}, WorkflowError),
            (ReportState.SUBMITTED, "assign_status", ("unexpected",), {}, WorkflowError),
            (ReportState.ACCEPTED, "assign_status", (ExecutionStatus.IN_PROGRESS,), {"reason": " "}, WorkflowError),
            (ReportState.ACCEPTED, "assign_status", (ExecutionStatus.DONE,), {}, WorkflowError),
            (ReportState.SUBMITTED, "assign_status", (ExecutionStatus.DONE,), {}, PermissionDenied),
        ):
            with self.subTest(state=state, method=method, arguments=arguments, error=error):
                event = make_event(created_by=self.dsk)
                make_assignee(event, self.staff.department, responsible_user=self.staff)
                report = make_report(event, self.period, state=state,
                                     execution_status=ExecutionStatus.DONE if state == ReportState.ACCEPTED else None)
                workflow = self.workflow if error is PermissionDenied else self.reviewer
                before = persisted_state(*REPORT_ROWS)
                with self.captureOnCommitCallbacks(execute=True) as callbacks, self.assertRaises(error):
                    getattr(workflow, method)(report, *arguments, **keywords)
                self.assertEqual(callbacks, [])
                self.assertEqual(persisted_state(*REPORT_ROWS), before)

    def test_effective_deadline_and_late_at_almaty_midnight(self):
        self.assertEqual(DeadlineResolver.current_period(date(2026, 9, 30)), self.period)
        self.assertIsNone(DeadlineResolver.current_period(date(2026, 10, 1)))
        self.assertEqual(DeadlineResolver.effective_deadline(self.period, self.report), date(2026, 9, 30))
        after_midnight = datetime(2026, 9, 30, 19, tzinfo=UTC)
        self.report.submitted_at = after_midnight
        self.assertTrue(DeadlineResolver.submission_timing(self.report).late)
        with self.captureOnCommitCallbacks(execute=True):
            extended = self.reviewer.change_deadline(self.report, date(2026, 10, 1))
        self.assertEqual(DeadlineResolver.effective_deadline(self.period, extended), date(2026, 10, 1))
        extended.submitted_at = after_midnight
        self.assertFalse(DeadlineResolver.submission_timing(extended).late)
        self.assertEqual(Notification.objects.filter(kind="DeadlineChanged").count(), 2)
        self.reviewer.change_deadline(extended, None)
        late = ReportWorkflow(self.staff, now=lambda: after_midnight).submit(extended)
        late.refresh_from_db()
        self.assertEqual((late.submitted_late, late.submitted_at, late.submitted_deadline),
                         (True, after_midnight, date(2026, 9, 30)))

    def test_submission_window_and_closed_period_use_fresh_data(self):
        early = ReportWorkflow(self.staff, now=lambda: datetime(2026, 8, 1, tzinfo=UTC))
        before = persisted_state(*REPORT_ROWS)
        with self.assertRaisesMessage(WorkflowError, "ещё не начался"):
            early.submit(self.report)
        self.assertEqual(persisted_state(*REPORT_ROWS), before)
        self.period.closed_at = timezone.now()
        self.period.save(update_fields=["closed_at"])
        with self.assertRaisesMessage(WorkflowError, "период закрыт"):
            self.workflow.submit(self.report)
        self.assertEqual(persisted_state(*REPORT_ROWS), before)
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

    def test_current_period_at_almaty_midnight_and_year_rollover(self):
        second = make_period(half=2)
        following = make_period(year=2027)
        for day, month, hour, minute, expected in (
            (30, 9, 18, 59, self.period), (30, 9, 19, 0, second),
            (31, 12, 18, 59, second), (31, 12, 19, 0, following),
        ):
            instant = datetime(2026, month, day, hour, minute, tzinfo=UTC)
            with self.subTest(instant=instant), patch("django.utils.timezone.now", return_value=instant):
                self.assertEqual(DeadlineResolver.current_period(), expected)

    def test_duplicate_event_period_is_rejected_by_database(self):
        from django.db import IntegrityError, transaction

        from apps.core.tests.factories import make_report
        from apps.reports.models import EventReport

        with self.assertRaises(IntegrityError), transaction.atomic():
            make_report(self.event, self.period)
        self.assertEqual(list(EventReport.objects.filter(event=self.event, reporting_period=self.period)), [self.report])

    def test_audit_failure_rolls_back_real_status_and_history_writes(self):
        submitted = self.workflow.submit(self.report)
        before = persisted_state(*REPORT_ROWS)

        def fail_audit(action, report, **kwargs):
            self.assertEqual(action, AuditAction.STATUS_ASSIGNED)
            report.refresh_from_db()
            self.assertEqual((report.state, report.execution_status), (ReportState.ACCEPTED, ExecutionStatus.DONE))
            self.assertEqual(report.status_history.get().to_status, ExecutionStatus.DONE)
            raise RuntimeError("audit unavailable")

        with (
            patch("apps.reports.workflow.AuditLogger.record", side_effect=fail_audit),
            self.captureOnCommitCallbacks(execute=True) as callbacks,
            self.assertRaisesMessage(RuntimeError, "audit unavailable"),
        ):
            self.reviewer.assign_status(submitted, ExecutionStatus.DONE)
        self.assertEqual(callbacks, [])
        self.assertEqual(persisted_state(*REPORT_ROWS), before)
