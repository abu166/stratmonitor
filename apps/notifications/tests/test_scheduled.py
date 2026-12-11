from datetime import date, timedelta
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.enums import ReportState, Role
from apps.core.tests.factories import (
    make_assignee, make_department, make_event, make_period, make_report, make_user,
)
from apps.notifications.models import Notification, NotificationLog, WeeklyDigestMarker
from apps.notifications.permissions import visible_notifications


class ScheduledNotificationsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.due = date(2026, 9, 30)
        cls.dsk = make_user(role=Role.DSK, mail_optional=False)
        department = make_department()
        cls.head = make_user(role=Role.DEPT_HEAD, department=department)
        cls.staff = make_user(department=department, mail_optional=False)
        cls.unassigned_staff = make_user(department=department)
        cls.official = make_user(role=Role.OFFICIAL)
        cls.event = make_event(created_by=cls.dsk, title="Собрать материалы")
        make_assignee(cls.event, department, responsible_user=cls.staff)
        make_assignee(cls.event, cls.official)
        cls.period = make_period(submission_deadline=cls.due + timedelta(days=5))
        cls.report = make_report(cls.event, cls.period, deadline_override=cls.due)

    def run_command(self, name, on):
        with (
            patch("apps.reports.deadlines.DeadlineResolver.local_date", return_value=on),
            self.captureOnCommitCallbacks(execute=True),
        ):
            call_command(name)

    def test_ladder_sends_all_configured_steps_only_once_and_escalates_on_day_three(self):
        days = (30, 14, 7, 3, 1, 0, -1, -3)
        for day in days:
            on = self.due - timedelta(days=day)
            self.run_command("deadline_reminders", on)
            self.run_command("deadline_reminders", on)
        steps = [f"d-{day}" for day in days if day >= 0]
        self.assertCountEqual(NotificationLog.objects.filter(
            event_report=self.report, user=self.staff,
        ).values_list("kind", flat=True), [*steps, "overdue-1", "overdue-3"])
        self.assertCountEqual(NotificationLog.objects.filter(user=self.dsk).values_list("kind", flat=True), ["overdue-3"])
        self.assertEqual(NotificationLog.objects.filter(kind="overdue-3", sent_on=self.due + timedelta(days=3)).count(), 4)
        self.assertEqual(Notification.objects.filter(kind="DeadlineReminder").count(), 18)
        self.assertEqual(Notification.objects.filter(kind="OverdueEscalation").count(), 7)
        self.assertFalse(Notification.objects.filter(user=self.unassigned_staff).exists())
        self.client.force_login(self.head)
        link = reverse("plan:detail", args=[self.event.pk], query={"period": self.period.pk})
        self.assertContains(self.client.get(reverse("contacts")), f'<a href="{link}">')
        self.assertTrue(all(link in message.body for message in mail.outbox))
        deliveries = [message.to[0] for message in mail.outbox]
        self.assertEqual(deliveries.count(self.staff.email), 4)
        self.assertEqual(deliveries.count(self.head.email), 8)
        self.assertEqual(deliveries.count(self.dsk.email), 1)

    def test_submitted_reports_and_closed_periods_are_not_reminded(self):
        self.report.state = ReportState.SUBMITTED
        self.report.save(update_fields=["state"])
        self.run_command("deadline_reminders", self.due)
        self.assertFalse(NotificationLog.objects.exists())
        self.report.state = ReportState.RETURNED
        self.report.save(update_fields=["state"])
        self.period.closed_at = timezone.now()
        self.period.save(update_fields=["closed_at"])
        self.run_command("deadline_reminders", self.due)
        self.assertFalse(NotificationLog.objects.exists())

    def test_digest_goes_only_to_editors_with_near_term_open_items(self):
        today = date(2026, 9, 21)
        no_items = make_user(role=Role.OFFICIAL)
        later = make_event(title="Задача за пределами двух недель")
        make_assignee(later, no_items)
        make_report(later, self.period, deadline_override=today + timedelta(days=15))
        completed = make_event(title="Принятая задача")
        make_assignee(completed, self.official)
        make_report(completed, self.period, state=ReportState.ACCEPTED)
        self.run_command("weekly_digest", today)
        notifications = Notification.objects.filter(kind="WeeklyDigest")
        self.assertCountEqual(notifications.values_list("user_id", flat=True),
                              [self.staff.pk, self.head.pk, self.official.pk])
        for user in (self.staff, self.head, self.official):
            notification = visible_notifications(user).get(kind="WeeklyDigest")
            digest_text = "\n".join([notification.text, *(item.text for item in notification.visible_digest_entries)])
            self.assertIn(self.event.title, digest_text)
            self.assertIn("30.09.2026", digest_text)
            self.assertNotIn(completed.title, digest_text)
            self.assertEqual(notification.digest_entries.get().event_id, self.event.pk)
        self.assertCountEqual([message.to[0] for message in mail.outbox], [self.head.email, self.official.email])
        self.client.force_login(self.official)
        link = reverse("plan:detail", args=[self.event.pk], query={"period": self.period.pk})
        self.assertContains(self.client.get(reverse("contacts")), f'<a href="{link}">')
        self.assertTrue(all(link in message.body for message in mail.outbox))

    def test_digest_marker_rolls_back_with_notice_and_deduplicates_across_almaty_week(self):
        monday = date(2026, 9, 21)
        with (
            patch("apps.notifications.scheduled.notify", side_effect=RuntimeError("notification unavailable")),
            self.assertRaises(RuntimeError),
        ):
            self.run_command("weekly_digest", monday)
        self.assertFalse(WeeklyDigestMarker.objects.exists())
        self.run_command("weekly_digest", monday)
        self.run_command("weekly_digest", monday + timedelta(days=6))
        self.assertEqual(self.head.notifications.filter(kind="WeeklyDigest").count(), 1)
        self.run_command("weekly_digest", monday + timedelta(days=7))
        self.assertEqual(self.head.notifications.filter(kind="WeeklyDigest").count(), 2)
        self.assertCountEqual(WeeklyDigestMarker.objects.filter(user=self.head).values_list("week_start", flat=True),
                              [monday, monday + timedelta(days=7)])

    def test_bell_rechecks_each_digest_entry_when_assignments_are_removed(self):
        other = make_event(title="Другое доступное мероприятие")
        assignment = make_assignee(other, self.official)
        make_report(other, self.period, deadline_override=self.due)
        self.run_command("weekly_digest", date(2026, 9, 21))
        self.client.force_login(self.official)
        url = reverse("contacts")
        self.assertContains(self.client.get(url), self.event.title)
        self.event.assignees.filter(assignable_id=self.official.pk, is_lead=False).delete()
        response = self.client.get(url)
        self.assertNotContains(response, self.event.title)
        self.assertContains(response, other.title)
        self.assertEqual(response.context["notification_unread_count"], 1)
        assignment.delete()
        response = self.client.get(url)
        self.assertNotContains(response, other.title)
        self.assertEqual(response.context["notification_unread_count"], 0)

    def test_mandatory_mail_intent_survives_queue_failure_and_recovers_once(self):
        on = self.due - timedelta(days=1)
        with (
            patch("apps.notifications.services.enqueue", side_effect=RuntimeError("queue unavailable")),
            self.assertLogs("apps.notifications.services", level="ERROR"),
        ):
            self.run_command("deadline_reminders", on)
        log = NotificationLog.objects.get(user=self.staff, event_report=self.report, kind="d-1")
        self.assertEqual(log.sent_on, on)
        notice = self.staff.notifications.get(kind="DeadlineReminder")
        self.assertIsNone(notice.mail_job_id)
        self.assertIs(notice.mail_mandatory, True)

        self.run_command("deadline_reminders", on)
        self.run_command("deadline_reminders", on)
        notice.refresh_from_db()
        self.assertIsNotNone(notice.mail_job_id)
        self.assertEqual([message.to for message in mail.outbox].count([self.staff.email]), 1)
        self.assertEqual(self.staff.notifications.filter(kind="DeadlineReminder").count(), 1)
