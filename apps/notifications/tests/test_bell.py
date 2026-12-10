from django.test import RequestFactory, TestCase

from apps.core.context import navigation
from apps.core.enums import Role
from apps.core.tests.factories import make_digest_entry, make_notification, make_user
from apps.notifications.models import WEEKLY_DIGEST


class NotificationBellTests(TestCase):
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
            self.assertEqual(len([item.display_text for item in context["latest_notifications"]]), 10)
        latest = make_notification(user, kind=WEEKLY_DIGEST)
        entry = make_digest_entry(latest)
        with self.assertNumQueries(3):
            context = navigation(request)
            self.assertIn(entry.text, context["latest_notifications"][0].display_text)
