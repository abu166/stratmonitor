from importlib import import_module

from django.apps import apps
from django.db import connection
from django.test import TestCase
from django.urls import reverse

from apps.core.enums import Half, Role
from apps.core.tests.factories import make_digest_entry, make_event, make_notification, make_period, make_user
from apps.notifications.models import WEEKLY_DIGEST


class LegacyNotificationPeriodTests(TestCase):
    def test_generated_legacy_text_restores_only_known_periods(self):
        user = make_user(role=Role.DSK)
        event = make_event(created_by=user)
        period = make_period(year=2024, half=Half.SECOND)
        legacy_period = "2024 · Второй период"
        legacy = [
            make_notification(user, event=event, kind=kind, text=text) for kind, text in (
                ("ReportSubmitted", f"Отчёт отправлен на проверку. Мероприятие {event.code}, {legacy_period}."),
                ("OverdueEscalation", f"Отчёт по мероприятию {event.code} за период {legacy_period} просрочен. Срок: 30.12.2024."),
                ("DeadlineReminder", f"Срок отчёта по мероприятию {event.code} за период {legacy_period}: 30.12.2024."),
                ("DeadlineChanged", f"Изменён срок отчёта за период {legacy_period} по мероприятию {event.code}."),
            )
        ]
        generic = make_notification(user, event=event, kind="DeadlineChanged",
                                    text=f"Изменён срок мероприятия {event.code}.")
        digest = make_notification(user, kind=WEEKLY_DIGEST)
        entry = make_digest_entry(digest, event, text=f"30.12.2024 · {event.code} · {event.title} · {legacy_period}")
        migration = import_module("apps.notifications.migrations.0005_digestentry_period_notification_period")
        migration.backfill_periods(apps, connection.schema_editor())
        for item in [*legacy, entry]:
            item.refresh_from_db()
            self.assertEqual(item.period_id, period.pk)
        generic.refresh_from_db()
        self.assertIsNone(generic.period_id)
        self.client.force_login(user)
        route = self.client.get(reverse("contacts"))
        link = reverse("plan:detail", args=[event.pk], query={"period": period.pk})
        self.assertContains(route, f'href="{link}#review"')
        self.assertContains(route, f'href="{link}"', count=4)
