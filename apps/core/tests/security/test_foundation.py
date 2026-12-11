from django.conf import settings
from django.contrib.sessions.models import Session
from django.test import Client, TestCase, override_settings
from django.urls import Resolver404, URLResolver, get_resolver, resolve, reverse

from apps.accounts.models import User
from apps.core.enums import Role
from apps.core.tests.factories import make_department, make_event, make_message, make_user


class WebSecurityTests(TestCase):
    def test_no_registration_route(self):
        from apps.accounts.urls import urlpatterns

        self.assertCountEqual([route.name for route in urlpatterns],
                              ["login", "logout", "profile", "set_password", "password_done", "password_request", "password_requested"])
        def routes(patterns, prefix=""):
            for pattern in patterns:
                path = prefix + str(pattern.pattern)
                if isinstance(pattern, URLResolver):
                    yield from routes(pattern.url_patterns, path)
                else:
                    yield path, pattern.name or ""

        for path, name in routes(get_resolver().url_patterns):
            with self.subTest(path=path, name=name):
                self.assertNotRegex(f"{path} {name}".lower(), r"register|registration|sign[-_]?up")
        for url in ("/register/", "/signup/", "/accounts/register/", "/accounts/signup/"):
            with self.subTest(url=url), self.assertRaises(Resolver404):
                resolve(url)

    def test_deactivated_account_loses_session(self):
        user = make_user()
        self.client.force_login(user)
        session_key = self.client.session.session_key
        User.objects.filter(pk=user.pk).update(is_active=False)
        response = self.client.get(reverse("home"))
        self.assertRedirects(response, f"{reverse('accounts:login')}?next=/")
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_default_headers_on_login_and_redirect_responses(self):
        for name in ("accounts:login", "home"):
            response = self.client.get(reverse(name))
            self.assertEqual(response["Content-Security-Policy"], (
                "default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
            ))
            self.assertEqual(response["X-Frame-Options"], "DENY")
            self.assertEqual(response["X-Content-Type-Options"], "nosniff")
            self.assertEqual(response["Referrer-Policy"], "strict-origin-when-cross-origin")
            self.assertEqual(response["Permissions-Policy"], "camera=(), microphone=(), geolocation=()")
            self.assertNotIn("Strict-Transport-Security", response)

    @override_settings(DEBUG=False, SECURE_HSTS_SECONDS=31536000, SECURE_SSL_REDIRECT=True)
    def test_hsts_only_on_https(self):
        self.assertIn("Strict-Transport-Security", self.client.get(reverse("accounts:login"), secure=True))
        response = self.client.get(reverse("accounts:login"))
        self.assertEqual(response.status_code, 301)
        self.assertNotIn("Strict-Transport-Security", response)

    @override_settings(DEBUG=True, SECURE_HSTS_SECONDS=31536000)
    def test_development_does_not_send_hsts(self):
        self.assertNotIn("Strict-Transport-Security", self.client.get(reverse("accounts:login"), secure=True))

    def test_sessions_are_database_backed_and_login_has_csrf(self):
        self.assertEqual(settings.SESSION_ENGINE, "django.contrib.sessions.backends.db")
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(settings.SESSION_COOKIE_SAMESITE, "Lax")
        self.assertEqual(Client(enforce_csrf_checks=True).post(reverse("accounts:login")).status_code, 403)

    def test_staff_flags_do_not_grant_admin_or_dsk_routes(self):
        department = make_department()
        user = make_user(department=department, is_staff=True, is_superuser=True)
        self.client.force_login(user)
        for name in (
            "adminpanel:users", "adminpanel:departments", "adminpanel:periods",
            "adminpanel:contacts", "adminpanel:audit", "plan:create", "plan:plans", "plan:directions",
            "review", "imports", "exports",
        ):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 403)

    def test_resolved_message_content_is_not_exposed_by_placeholder(self):
        user = make_user(role=Role.LEADERSHIP)
        event = make_event()
        make_message(event, body="<script>alert(1)</script>")
        self.client.force_login(user)
        response = self.client.get(reverse("plan:detail", args=[event.pk]), {"tab": "chat"})
        self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")

    @override_settings(DEBUG=False, SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True)
    def test_https_cookies_use_db_session_identifier(self):
        from django.contrib.auth import SESSION_KEY

        user = make_user()
        url = reverse("accounts:login")
        client = Client(enforce_csrf_checks=True)
        page = client.get(url, secure=True)
        self.assertContains(page, 'name="csrfmiddlewaretoken"')
        self.assertTrue(page.cookies[settings.CSRF_COOKIE_NAME]["secure"])
        response = client.post(url, {
            "username": user.email, "password": "Университет2026",
            "csrfmiddlewaretoken": client.cookies[settings.CSRF_COOKIE_NAME].value,
        }, secure=True, HTTP_REFERER=f"https://testserver{url}")
        self.assertEqual(response.status_code, 302)
        cookie = response.cookies[settings.SESSION_COOKIE_NAME]
        self.assertTrue(cookie["secure"])
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertEqual(Session.objects.get(session_key=cookie.value).get_decoded()[SESSION_KEY], str(user.pk))

    def test_authenticated_page_loads_only_bundled_assets(self):
        import re

        self.client.force_login(make_user())
        page = self.client.get(reverse("home")).content.decode()
        self.assertEqual(re.findall(r'<script\b[^>]*\bsrc="([^"]+)"', page), ["/static/dist/app.js"])
        self.assertEqual(re.findall(r'<link\b[^>]*rel="stylesheet"[^>]*href="([^"]+)"', page), ["/static/dist/app.css"])
        self.assertNotRegex(page, r"<script\b(?![^>]*\b(?:src=|type=\"application/json\"))")
