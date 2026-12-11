from html.parser import HTMLParser

from django.test import TestCase
from django.urls import reverse

from .factories import make_notification, make_user


class Elements(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class AccessibleLayoutTests(TestCase):
    def test_sidebar_dialog_and_disclosure_keyboard_hooks_render_with_typed_buttons(self):
        user = make_user()
        make_notification(user)
        self.client.force_login(user)
        html = self.client.get(reverse("contacts")).content.decode()
        tags = Elements(html).tags
        first_link = next(attrs for name, attrs in tags if name == "a")
        self.assertEqual(first_link.get("href"), "#content")
        content = next(attrs for name, attrs in tags if name == "main" and attrs.get("id") == "content")
        self.assertEqual(content["tabindex"], "-1")
        shell = next(attrs for _, attrs in tags if attrs.get("x-data") == "siteNavigation")
        self.assertEqual(shell["@keydown.escape.window"], "dismiss")
        self.assertEqual(shell["@keydown.tab.window"], "trapFocus")
        sidebar = next(attrs for name, attrs in tags if name == "aside" and attrs.get("id") == "sidebar")
        self.assertEqual(sidebar[":role"], "sidebarRole")
        self.assertEqual(sidebar[":aria-modal"], "sidebarModal")
        self.assertEqual(sidebar.get("x-ref"), "sidebar")
        main = next(attrs for _, attrs in tags if attrs.get("class") == "app-main")
        self.assertEqual(main[":inert"], "sidebarModal")
        trigger = next(attrs for _, attrs in tags if attrs.get("aria-controls") == "sidebar")
        self.assertEqual(trigger.get("x-ref"), "trigger")
        disclosures = [attrs for name, attrs in tags if name == "details" and "data-disclosure" in attrs]
        self.assertEqual([attrs.get("name") for attrs in disclosures], ["topbar-disclosure", "topbar-disclosure"])
        self.assertEqual([attrs.get("type") for name, attrs in tags if name == "button"],
                         ["button", "button", "button", "submit", "submit", "submit", "submit"])
