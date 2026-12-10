from django.core import mail
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from apps.core.enums import JobStatus, Role
from apps.core.jobs import Job
from apps.core.tests.factories import make_assignee, make_department, make_event, make_notification, make_user
from apps.notifications.models import Notification
from apps.notifications.services import notify


class NotificationTests(TestCase):
    def test_bell_shows_ten_and_read_actions_are_owner_scoped(self):
        user = make_user(department=make_department())
        event = make_event()
        make_assignee(event, user.department, responsible_user=user)
        oldest = make_notification(user, text="Уведомление вне десятки")
        for index in range(9):
            make_notification(user, text=f"Уведомление №{index}")
        current = make_notification(user, event=event, text="Откройте мероприятие")
        hidden = make_notification(user, event=make_event(), text="Недоступное мероприятие")
        foreign = make_notification()
        self.client.force_login(user)
        home = self.client.get(reverse("home"))
        self.assertEqual(home.context["notification_unread_count"], 11)
        self.assertNotContains(home, oldest.text)
        self.assertNotContains(home, hidden.text)
        self.assertContains(home, f'<a href="{reverse("plan:detail", args=[event.pk])}">{current.text}</a>')
        read = reverse("notifications:read", args=[current.pk])
        self.assertEqual(self.client.get(read).status_code, 405)
        self.assertEqual(self.client.post(reverse("notifications:read", args=[foreign.pk])).status_code, 404)
        self.assertEqual(self.client.post(read, {"next": "https://elsewhere.invalid/"}).url, reverse("home"))
        current.refresh_from_db()
        self.assertIsNotNone(current.read_at)
        self.assertEqual(self.client.post(reverse("notifications:read_all")).status_code, 302)
        self.assertEqual(self.client.get(reverse("home")).context["notification_unread_count"], 0)
        foreign.refresh_from_db()
        self.assertIsNone(foreign.read_at)

    @override_settings(PUBLIC_BASE_URL="https://stratmonitor.test")
    def test_profile_opt_out_and_mandatory_mail(self):
        user = make_user()
        self.client.force_login(user)
        profile = reverse("accounts:profile")
        self.assertContains(self.client.get(profile), "Получать необязательные письма")
        self.assertEqual(self.client.post(profile, {"role": Role.ADMIN}).status_code, 302)
        user.refresh_from_db()
        self.assertFalse(user.mail_optional)
        self.assertEqual(user.role, Role.STAFF)
        with self.captureOnCommitCallbacks(execute=True):
            notify([user], "Optional", None, "Срок отчёта & документы", mail=True)
            notify([user, user], "Mandatory", None, "Обязательное напоминание", mail=True, mandatory=True)
        self.assertEqual(user.notifications.count(), 2)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("СтратМонитор", mail.outbox[0].subject)
        self.assertIn("https://stratmonitor.test/calendar/", mail.outbox[0].body)
        self.assertEqual(self.client.post(profile, {"mail_optional": "on"}).status_code, 302)
        user.refresh_from_db()
        self.assertTrue(user.mail_optional)

    def test_assignment_and_deadline_change_dispatch(self):
        dsk = make_user(role=Role.DSK)
        department = make_department()
        head = make_user(role=Role.DEPT_HEAD, department=department)
        first = make_user(department=department)
        second = make_user(department=department)
        official = make_user(role=Role.OFFICIAL)
        direction = make_event().direction
        payload = {
            "direction": direction.pk, "code": "1.4.5", "title": "Новое мероприятие", "target_type": "binary",
            "target_year": 2026, "deadline": "2026-09-20", "assignments-TOTAL_FORMS": 2,
            "assignments-INITIAL_FORMS": 0, "assignments-0-department": department.pk,
            "assignments-0-responsible_user": first.pk, "assignments-0-is_lead": "on",
            "assignments-1-official": official.pk,
        }
        self.client.force_login(dsk)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("plan:create"), payload)
        self.assertEqual(response.status_code, 302)
        rows = Notification.objects.filter(kind="AssignedToEvent")
        self.assertCountEqual(rows.values_list("user_id", flat=True), [head.pk, first.pk, official.pk])
        event = rows.first().event
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("plan:edit", args=[event.pk]), payload | {
                "assignments-INITIAL_FORMS": 2, "assignments-0-responsible_user": second.pk, "deadline": "2026-09-25",
            })
        self.assertEqual(response.status_code, 302)
        self.assertCountEqual(rows.values_list("user_id", flat=True), [head.pk, first.pk, official.pk, second.pk])
        self.assertCountEqual(Notification.objects.filter(kind="DeadlineChanged").values_list("user_id", flat=True),
                              [head.pk, second.pk, official.pk])
        self.assertEqual(len(mail.outbox), 7)


class NotificationWorkerTests(TransactionTestCase):
    @override_settings(JOBS_EAGER=False)
    def test_worker_sends_post_commit_job(self):
        user = make_user()
        with transaction.atomic():
            notify([user], "AssignedToEvent", None, "Новое назначение", mail=True)
            self.assertFalse(Job.objects.exists())
        self.assertEqual(Job.objects.get().status, JobStatus.QUEUED)
        call_command("run_worker", once=True)
        self.assertEqual(Job.objects.get().status, JobStatus.DONE)
        self.assertEqual([message.to for message in mail.outbox], [[user.email]])
