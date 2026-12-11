from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event as Signal
from unittest import skipUnless

from django.db import connection, connections, transaction
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse

from apps.core.enums import Role
from apps.core.locking import for_update
from apps.core.tests.factories import make_assignee, make_current_period, make_department, make_event, make_report, make_user
from apps.notifications.models import Notification
from apps.reports.models import ReportingPeriod


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locking")
@override_settings(JOBS_EAGER=False)
class PeriodAndReportLockTests(TransactionTestCase):
    def test_report_save_waits_for_revocation_then_checks_current_department(self):
        department, other = make_department(), make_department()
        editor = make_user(role=Role.STAFF, department=department)
        event, period = make_event(), make_current_period()
        make_assignee(event, department, responsible_user=editor)
        report = make_report(event, period)
        client = Client()
        client.force_login(editor)
        actor_lock_attempted = Signal()

        def save_report():
            def before_query(execute, sql, params, many, context):
                if 'FROM "users"' in sql and "FOR NO KEY UPDATE" in sql:
                    actor_lock_attempted.set()
                return execute(sql, params, many, context)

            try:
                with connection.execute_wrapper(before_query):
                    return client.post(reverse("plan:reports:draft", args=[event.pk, period.pk]), {
                        "revision": report.revision, "executor_comment": "Не должно быть сохранено",
                    }).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                current = for_update(type(editor).objects.all()).get(pk=editor.pk)
                current.department = other
                current.save(update_fields=["department"])
                response = pool.submit(save_report)
                self.assertTrue(actor_lock_attempted.wait(timeout=10))
                self.assertFalse(response.done())
            self.assertEqual(response.result(timeout=10), 404)
        report.refresh_from_db()
        self.assertEqual(report.executor_comment, "")

    def test_period_deadline_notification_does_not_deadlock_with_report_save(self):
        period = make_current_period()
        event = make_event()
        report = make_report(event, period)
        owner = make_user(role=Role.OFFICIAL)
        make_assignee(event, owner)
        reviewer = make_user(role=Role.DSK)
        editor, admin = Client(), Client()
        editor.force_login(owner)
        admin.force_login(reviewer)
        period_locked, save_waiting_for_period = Signal(), Signal()
        deadline = period.submission_deadline + timedelta(days=2)

        def edit_period():
            try:
                with transaction.atomic():
                    for_update(ReportingPeriod.objects.all()).get(pk=period.pk)
                    period_locked.set()
                    if not save_waiting_for_period.wait(timeout=10):
                        raise AssertionError("Report save did not attempt the period lock")
                    return admin.post(reverse("adminpanel:periods_edit", args=[period.pk]), {
                        "revision": period.revision, "submission_opens_on": period.submission_opens_on.isoformat(),
                        "submission_deadline": deadline.isoformat(),
                    }).status_code
            finally:
                connections.close_all()

        def save_report():
            def before_query(execute, sql, params, many, context):
                if 'FROM "reporting_periods"' in sql and "FOR " in sql and "UPDATE" in sql:
                    # The old writer already held an exclusive event lock here.
                    save_waiting_for_period.set()
                return execute(sql, params, many, context)

            try:
                if not period_locked.wait(timeout=10):
                    raise AssertionError("Period edit did not acquire its row lock")
                with connection.execute_wrapper(before_query):
                    return editor.post(reverse("plan:reports:draft", args=[event.pk, period.pk]), {
                        "revision": report.revision, "executor_comment": "Сведения сохранены",
                    }).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = [pool.submit(edit_period), pool.submit(save_report)]
            self.assertEqual([response.result(timeout=20) for response in responses], [302, 302])
        period.refresh_from_db()
        report.refresh_from_db()
        self.assertEqual(period.submission_deadline, deadline)
        self.assertEqual(report.executor_comment, "Сведения сохранены")
        self.assertTrue(Notification.objects.filter(user=owner, event=event, kind="DeadlineChanged").exists())
