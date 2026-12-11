from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.tests.form_client import FormClient
from apps.core.enums import JobStatus, Role
from apps.core.jobs import Job, run_job
from apps.core.tests.factories import (
    make_assignee, make_department, make_event, make_job, make_notification, make_personal_event, make_user,
)
from apps.notifications.models import Notification
from apps.notifications.services import notify


class NotificationTests(TestCase):
    client_class = FormClient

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
        original_read_at = current.read_at
        self.assertIsNotNone(original_read_at)
        with patch("apps.notifications.views.timezone.now", return_value=original_read_at + timedelta(minutes=1)):
            self.assertEqual(self.client.post(read).status_code, 302)
            self.assertEqual(self.client.post(reverse("notifications:read_all")).status_code, 302)
        current.refresh_from_db()
        hidden.refresh_from_db()
        self.assertEqual(current.read_at, original_read_at)
        self.assertIsNone(hidden.read_at)
        self.assertEqual(self.client.get(reverse("home")).context["notification_unread_count"], 0)
        foreign.refresh_from_db()
        self.assertIsNone(foreign.read_at)

    @override_settings(PUBLIC_BASE_URL="https://stratmonitor.test")
    def test_profile_opt_out_and_mandatory_mail(self):
        user = make_user()
        self.client.force_login(user)
        profile = reverse("accounts:profile")
        self.assertContains(self.client.get(profile), "Получать необязательные письма")
        revision = self.client.get(profile).context["form"]["revision"].value()
        self.assertEqual(self.client.post(profile, {"role": Role.ADMIN, "revision": revision}).status_code, 302)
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
        revision = self.client.get(profile).context["form"]["revision"].value()
        self.assertEqual(self.client.post(profile, {"mail_optional": "on", "revision": revision}).status_code, 302)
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
        job = Job.objects.get()
        self.assertEqual(job.status, JobStatus.QUEUED)
        self.assertEqual(job.payload, {"user_id": user.pk, "notification_id": user.notifications.get().pk, "mandatory": False})
        call_command("run_worker", once=True)
        self.assertTrue(connection.get_autocommit())
        self.assertEqual(Job.objects.get().status, JobStatus.DONE)
        self.assertEqual([message.to for message in mail.outbox], [[user.email]])

    @override_settings(JOBS_EAGER=False)
    def test_worker_skips_deactivated_recipients_and_revoked_event_visibility(self):
        event = make_event()
        revoked = make_user(role=Role.OFFICIAL)
        inactive = make_user(role=Role.OFFICIAL)
        revoked_assignment = make_assignee(event, revoked)
        make_assignee(event, inactive, is_lead=False)
        notify([revoked, inactive], "AssignedToEvent", event, "Мероприятие", mail=True)
        self.assertEqual(Job.objects.count(), 2)
        revoked_assignment.delete()
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])
        for job in Job.objects.all():
            run_job(job.pk)
        self.assertEqual(mail.outbox, [])

    @override_settings(JOBS_EAGER=False)
    def test_worker_resolves_current_email_and_checks_personal_event_owner(self):
        recipient, other = make_user(), make_user()
        event = make_personal_event(recipient, remind_at=timezone.now(), title="Моё напоминание")
        moved = make_personal_event(recipient, remind_at=timezone.now(), title="Чужое напоминание")
        call_command("personal_reminders")
        self.assertEqual(Job.objects.count(), 2)
        recipient.email = "new-address@example.test"
        recipient.save(update_fields=["email"])
        moved.user = other
        moved.save(update_fields=["user"])
        for job in Job.objects.all():
            run_job(job.pk)
        self.assertEqual([message.to for message in mail.outbox], [[recipient.email]])
        self.assertIn(event.title, mail.outbox[0].body)
        self.assertNotIn(moved.title, mail.outbox[0].body)

    def test_worker_discards_legacy_jobs_without_recipient_and_source_ids(self):
        job = make_job(payload={
            "recipient_list": ["previous-address@example.test"], "subject": "Сохранённое письмо",
            "message": "Данные из прежнего задания", "from_email": "notifications@example.test",
        })
        run_job(job.pk)
        self.assertEqual(mail.outbox, [])
        job.refresh_from_db()
        self.assertEqual((job.status, job.payload), (JobStatus.DONE, {}))
