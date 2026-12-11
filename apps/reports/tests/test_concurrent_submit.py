from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import close_old_connections
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse

from apps.audit.models import AuditLog
from apps.chat.models import EventMessage
from apps.core.jobs import Job
from apps.notifications.models import Notification
from apps.core.enums import AuditAction, ReportState, Role
from apps.core.tests.factories import make_assignee, make_current_period, make_event, make_report, make_user
from apps.reports.permissions import can_submit_report


@override_settings(JOBS_EAGER=False)
class ConcurrentSubmissionTests(TransactionTestCase):
    def test_two_eligible_requests_can_only_submit_once(self):
        user = make_user(role=Role.OFFICIAL)
        event = make_event()
        period = make_current_period()
        make_assignee(event, user)
        report = make_report(event, period)
        clients = (Client(), Client())
        for client in clients:
            client.force_login(user)
        barrier = Barrier(2)

        def authorize_both(actor, candidate):
            allowed = can_submit_report(actor, candidate)
            barrier.wait(timeout=10)
            return allowed

        def submit(client):
            route = reverse("plan:reports:submit", args=[event.pk, period.pk])
            try:
                return client.post(route, {"actual_binary": "yes", "revision": report.revision}, HTTP_ACCEPT="application/json")
            finally:
                close_old_connections()

        with (
            patch("apps.reports.views.can_submit_report", side_effect=authorize_both),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            responses = list(pool.map(submit, clients))
        self.assertCountEqual([response.status_code for response in responses], [302, 409])
        conflict = next(response for response in responses if response.status_code == 409)
        self.assertEqual(conflict.json()["error"],
                         "Запись изменилась, пока вы её редактировали. Обновите страницу и проверьте актуальные данные.")
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.SUBMITTED)
        self.assertEqual(AuditLog.objects.get(action=AuditAction.REPORT_SUBMITTED, subject_id=str(report.pk)).user, user)
        message = EventMessage.objects.get(event=event)
        self.assertIsNone(message.user_id)
        notification = Notification.objects.get(event=event, kind="ReportSubmitted")
        self.assertEqual((notification.user_id, notification.text), (event.created_by_id, message.body))
        self.assertEqual(Job.objects.get().payload["notification_id"], notification.pk)
