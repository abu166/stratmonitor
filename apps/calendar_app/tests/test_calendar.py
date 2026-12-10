from datetime import timedelta
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.calendar_app.models import PersonalEvent
from apps.core.enums import ExecutionStatus, Role
from apps.core.tests.factories import (
    make_assignee, make_current_period, make_department, make_event, make_personal_event, make_report, make_user,
)
from apps.notifications.models import Notification


class CalendarTests(TestCase):
    def test_month_shows_visible_deadlines_and_only_own_personal_events(self):
        today = timezone.localdate()
        self.month = today.strftime("%Y-%m")
        department = make_department()
        user = make_user(department=department)
        period = make_current_period(submission_deadline=today)
        event = make_event(deadline=today, title="Видимое мероприятие")
        report = make_report(event, period, deadline_override=today, execution_status=ExecutionStatus.PARTIAL)
        make_assignee(event, department)
        make_event(deadline=today, title="Чужое мероприятие")
        mine = make_personal_event(user, title="Моё событие")
        make_personal_event(title="Чужое личное событие")
        self.client.force_login(user)
        response = self.client.get(reverse("calendar"), {"month": self.month})
        self.assertContains(response, "Видимое мероприятие")
        self.assertContains(response, f"Отчёт · {report.event.code}")
        self.assertContains(response, "Приём отчётов")
        self.assertContains(response, "bg-amber-100")
        self.assertContains(response, mine.title)
        self.assertNotContains(response, "Чужое")
        self.assertContains(response, "Предыдущий месяц")
        self.assertContains(response, "Следующий месяц")
        self.assertContains(self.client.get(reverse("calendar"), {"month": "2026-13"}), "Укажите корректный месяц.")

    def test_owner_only_crud_and_reminder_reschedule(self):
        owner = make_user()
        self.client.force_login(owner)
        create = reverse("personal:create")
        self.assertContains(self.client.get(create), "Новое личное событие")
        payload = {
            "title": "Годовой отчёт", "starts_at": "2026-12-15T16:00",
            "ends_at": "2026-12-15T17:00", "remind_at": "2026-12-15T15:45",
            "user": make_user().pk, "reminded_at": "2026-12-15T15:00",
        }
        self.assertContains(self.client.post(create, payload | {"ends_at": "2026-12-15T15:00"}),
                            "Окончание должно быть не раньше начала.")
        self.assertEqual(self.client.post(create, payload).status_code, 302)
        event = PersonalEvent.objects.get(user=owner)
        self.assertIsNone(event.reminded_at)
        detail, edit, delete = (reverse(f"personal:{action}", args=[event.pk]) for action in ("detail", "edit", "delete"))
        for user in (make_user(role=Role.ADMIN, is_superuser=True), make_user(role=Role.DSK), make_user()):
            self.client.force_login(user)
            for url in (detail, edit, delete):
                self.assertEqual(self.client.get(url).status_code, 404)
            for url in (edit, delete):
                self.assertEqual(self.client.post(url, payload).status_code, 404)
        self.client.force_login(owner)
        self.assertContains(self.client.get(detail), "15.12.2026 16:00")
        self.assertContains(self.client.get(edit), 'value="2026-12-15T16:00"')
        event.reminded_at = timezone.now()
        event.save(update_fields=["reminded_at"])
        self.client.post(edit, payload | {"title": "Уточнённый отчёт"})
        event.refresh_from_db()
        self.assertIsNotNone(event.reminded_at)
        self.client.post(edit, payload | {"remind_at": "2026-12-15T15:30"})
        event.refresh_from_db()
        self.assertIsNone(event.reminded_at)
        self.assertContains(self.client.get(delete), event.title)
        self.assertEqual(self.client.post(delete).status_code, 302)
        self.assertFalse(PersonalEvent.objects.filter(pk=event.pk).exists())

    def test_personal_reminders_are_idempotent(self):
        now = timezone.now()
        event = make_personal_event(starts_at=now + timedelta(hours=1), remind_at=now - timedelta(minutes=1))
        later = make_personal_event(starts_at=now + timedelta(hours=3), remind_at=now + timedelta(hours=1))
        disabled = make_personal_event(make_user(is_active=False), remind_at=now - timedelta(minutes=1))
        with self.captureOnCommitCallbacks(execute=True):
            call_command("personal_reminders", stdout=StringIO())
            call_command("personal_reminders", stdout=StringIO())
        for item in (event, later, disabled):
            item.refresh_from_db()
        self.assertIsNotNone(event.reminded_at)
        self.assertIsNone(later.reminded_at)
        self.assertIsNone(disabled.reminded_at)
        row = Notification.objects.get(kind="PersonalEventReminder")
        self.assertEqual(row.user_id, event.user_id)
        self.assertIsNone(row.event_id)
        self.assertEqual([message.to for message in mail.outbox], [[event.user.email]])
