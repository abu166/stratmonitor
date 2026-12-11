from datetime import UTC, datetime, timedelta
from io import StringIO
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.tests.form_client import FormClient
from apps.calendar_app.models import PersonalEvent
from apps.core.enums import ExecutionStatus, Role
from apps.core.tests.factories import (
    make_assignee, make_current_period, make_department, make_event, make_personal_event, make_report, make_user,
)
from apps.core.tests.state import persisted_state
from apps.notifications.models import Notification


class CalendarTests(TestCase):
    client_class = FormClient

    @patch("django.utils.timezone.now", return_value=datetime(2026, 9, 30, 19, tzinfo=UTC))
    def test_month_shows_visible_deadlines_and_only_own_personal_events(self, _now):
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
        self.assertContains(response, "Видимое мероприятие", count=1)
        self.assertContains(response, f"Отчёт · {report.event.code}")
        self.assertContains(response, period.option_label)
        from apps.plan.navigation import card_url

        origin = reverse("calendar", query={"month": self.month})
        card = self.client.get(card_url(event.pk, period.pk, origin=origin))
        self.assertContains(card, "← Календарь")
        self.assertEqual(card.context["back_url"], origin)
        self.assertContains(response, "bg-amber-100")
        self.assertContains(response, "ЧАСТИЧНО ИСПОЛНЕНО")
        self.assertContains(response, mine.title)
        self.assertNotContains(response, "Чужое")
        self.assertContains(response, "Предыдущий месяц")
        self.assertContains(response, "Следующий месяц")
        self.assertContains(self.client.get(reverse("calendar"), {"month": "2026-13"}), "Укажите корректный месяц.")

    def test_busy_day_links_to_paginated_owner_scoped_agenda(self):
        now = timezone.now()
        day = timezone.localdate(now)
        owner, other = make_user(), make_user()
        for number in range(30):
            make_personal_event(owner, title=f"Встреча {number:02}", starts_at=now)
        make_personal_event(other, title="Чужое приватное событие", starts_at=now)
        self.client.force_login(owner)
        agenda = reverse("calendar_agenda", args=[day.isoformat()])
        month = self.client.get(reverse("calendar"), {"month": day.strftime("%Y-%m")})
        self.assertContains(month, f'href="{agenda}"')
        self.assertContains(month, "ещё 26")
        self.assertContains(month, "Встреча 00", count=1)
        self.assertNotContains(month, "Встреча 04")
        first = self.client.get(agenda)
        self.assertContains(first, "Встреча 24")
        self.assertNotContains(first, "Встреча 25")
        self.assertNotContains(first, "Чужое приватное событие")
        self.assertContains(self.client.get(agenda, {"page": 2}), "Встреча 29")
        self.assertEqual(self.client.get(reverse("calendar_agenda", args=["2026-02-30"])).status_code, 404)
        self.assertContains(self.client.get(reverse("calendar"), {"month": "0001-01"}), "В этом месяце событий нет.")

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
        for role, flagged in ((Role.ADMIN, False), (Role.DSK, False), (Role.STAFF, True), (Role.STAFF, False)):
            with self.subTest(role=role, flagged=flagged):
                user = make_user(role=role, is_staff=flagged, is_superuser=flagged)
                foreign = make_personal_event(owner, title=f"Закрытые сведения {user.pk}", notes="Личная заметка")
                self.client.force_login(user)
                before = persisted_state(PersonalEvent)
                for name in ("detail", "edit", "delete"):
                    url = reverse(f"personal:{name}", args=[foreign.pk])
                    response = self.client.get(url)
                    for marker in (foreign.title, foreign.notes):
                        self.assertNotContains(response, marker, status_code=404)
                    if name != "detail":
                        response = self.client.post(url, payload | {"title": "Подмена"})
                        self.assertNotContains(response, foreign.title, status_code=404)
                    self.assertEqual(persisted_state(PersonalEvent), before)
        self.client.force_login(owner)
        self.assertContains(self.client.get(detail), "15.12.2026 16:00")
        self.assertContains(self.client.get(edit), 'value="2026-12-15T16:00"')
        event.reminded_at = timezone.now()
        event.save(update_fields=["reminded_at"])
        self.client.post(edit, payload | {"title": "Уточнённый отчёт"})
        event.refresh_from_db()
        self.assertIsNotNone(event.reminded_at)
        self.assertEqual((event.title, event.user_id), ("Уточнённый отчёт", owner.pk))
        self.client.post(edit, payload | {"remind_at": "2026-12-15T15:30"})
        event.refresh_from_db()
        self.assertIsNone(event.reminded_at)
        self.assertEqual(event.remind_at, datetime(2026, 12, 15, 10, 30, tzinfo=UTC))
        self.assertContains(self.client.get(delete), event.title)
        self.assertEqual(self.client.post(delete).status_code, 302)
        self.assertFalse(PersonalEvent.objects.filter(pk=event.pk).exists())

    @patch("django.utils.timezone.now", return_value=datetime(2026, 12, 31, 19, tzinfo=UTC))
    def test_personal_reminders_are_idempotent(self, _now):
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
        self.client.force_login(event.user)
        link = reverse("personal:detail", args=[event.pk])
        response = self.client.get(reverse("contacts"))
        self.assertContains(response, f'<a href="{link}">Напоминание:')
        self.assertIn(link, mail.outbox[0].body)
        self.assertEqual([message.to for message in mail.outbox], [[event.user.email]])

    def test_personal_delete_confirms_and_returns_to_local_event_month_with_empty_state(self):
        owner = make_user()
        # 20:00 UTC is the first day of the following month in Almaty.
        event = make_personal_event(owner, starts_at=datetime(2024, 7, 31, 20, tzinfo=UTC),
                                    title="Д" * 200, notes="З" * 250)
        csrf = FormClient(enforce_csrf_checks=True)
        csrf.force_login(owner)
        detail, delete = (reverse(f"personal:{action}", args=[event.pk]) for action in ("detail", "delete"))
        response = csrf.get(detail)
        self.assertContains(response, f'<h1 class="wrap-anywhere">{event.title}</h1>')
        self.assertContains(response, f'<p class="wrap-anywhere">{event.notes}</p>')
        self.assertEqual(csrf.post(delete).status_code, 403)
        response = csrf.get(delete)
        self.assertContains(response, "Удалить личное событие")
        self.assertContains(response, event.title)
        self.assertTrue(PersonalEvent.objects.filter(pk=event.pk).exists())
        response = csrf.post(delete, {"csrfmiddlewaretoken": csrf.cookies["csrftoken"].value}, follow=True)
        self.assertRedirects(response, reverse("calendar", query={"month": "2024-08"}))
        self.assertContains(response, "Личное событие удалено.")
        self.assertContains(response, "В этом месяце событий нет.", count=1)
        html = response.content.decode()
        self.assertLess(html.index("В этом месяце событий нет."), html.index('class="calendar-table block md:table"'))
