from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.core.context import navigation
from apps.core.enums import Role
from apps.core.tests.factories import make_digest_entry, make_notification, make_user
from apps.notifications.models import WEEKLY_DIGEST


class NotificationBellTests(TestCase):
    def test_mark_read_returns_to_the_bell_on_the_same_page(self):
        user = make_user()
        item = make_notification(user)
        self.client.force_login(user)
        origin = reverse("contacts")
        target = f"{origin}#notification-bell"
        page = self.client.get(origin)
        self.assertContains(page, "Не прочитано")
        self.assertContains(page, f'name="next" value="{target}"')
        response = self.client.post(reverse("notifications:read", args=[item.pk]), {"next": target}, follow=True)
        self.assertRedirects(response, target)
        self.assertContains(response, 'id="notification-bell"')
        self.assertNotContains(response, "Не прочитано")

    def test_only_weekly_digests_in_the_latest_slice_fetch_entries(self):
        user = make_user(role=Role.DSK)
        old = make_notification(user, kind=WEEKLY_DIGEST)
        make_digest_entry(old)
        for _ in range(10):
            make_notification(user)
        request = RequestFactory().get("/")
        request.user = user
        with self.assertNumQueries(2):
            context = navigation(request)
            self.assertEqual(context["notification_unread_count"], 11)
            self.assertEqual(len(context["latest_notifications"]), 10)
        latest = make_notification(user, kind=WEEKLY_DIGEST)
        entry = make_digest_entry(latest)
        with self.assertNumQueries(3):
            context = navigation(request)
            self.assertIn(entry.text, [item.text for item in context["latest_notifications"][0].visible_digest_entries])

    def test_bell_caps_digest_and_full_page_checks_owner_and_visibility(self):
        from django.urls import reverse

        from apps.core.tests.factories import make_event, make_observer

        user, other = make_user(), make_user(role=Role.DSK)
        digest = make_notification(user, kind=WEEKLY_DIGEST)
        visible = make_event()
        make_observer(visible, user)
        make_digest_entry(digest, text="Чужая запись")
        for index in range(28):
            make_digest_entry(digest, visible, text=f"Срок отчёта {index:02}")
        self.client.force_login(user)
        home = self.client.get(reverse("home"))
        self.assertContains(home, "Срок отчёта 02")
        self.assertNotContains(home, "Срок отчёта 03")
        detail = reverse("notifications:digest", args=[digest.pk])
        self.assertContains(home, f'href="{detail}"')
        page = self.client.get(detail)
        self.assertEqual(len(page.context["page"]), 25)
        self.assertNotContains(page, "Чужая запись")
        self.assertContains(self.client.get(detail, {"page": 2}), "Срок отчёта 27")
        self.client.force_login(other)
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.client.force_login(user)
        visible.observers.all().delete()
        self.assertEqual(self.client.get(detail).status_code, 404)
