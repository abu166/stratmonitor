from urllib.parse import urlsplit

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.audit.models import AuditLog
from apps.core.enums import AuditAction
from apps.core.tests.factories import make_user


@override_settings(PUBLIC_BASE_URL="https://monitor.example.test")
class PasswordRequestTests(TestCase):
    def test_password_link_neutral_for_active_unknown_and_inactive_addresses(self):
        user = make_user()
        inactive = make_user(is_active=False)
        url = reverse("accounts:password_request")
        self.assertContains(self.client.get(reverse("accounts:login")), "Забыли пароль?")
        for index, email in enumerate((user.email.upper(), "unknown@example.test", inactive.email)):
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(url, {"email": email}, follow=True)
            self.assertContains(response, "Если адрес зарегистрирован, мы отправили на него ссылку для установки пароля.")
            self.assertEqual(len(mail.outbox), 1, index)
        self.assertEqual(mail.outbox[0].to, [user.email])
        token_url = next(word for word in mail.outbox[0].body.split() if word.startswith("https:"))
        path = urlsplit(token_url).path
        self.assertEqual(self.client.get(path).status_code, 302)
        user.credential_version += 1
        user.save(update_fields=["credential_version"])
        self.assertFalse(self.client.get(path).context["validlink"])
        self.assertEqual(AuditLog.objects.filter(action=AuditAction.PASSWORD_LINK, changes={"origin": "self_service"}).count(), 3)

    def test_rate_limit_applies_even_when_addresses_are_different(self):
        url = reverse("accounts:password_request")
        for index in range(5):
            self.assertEqual(self.client.post(url, {"email": f"unknown{index}@example.test"}).status_code, 302)
        response = self.client.post(url, {"email": "sixth@example.test"})
        self.assertContains(response, "Повторите попытку через", status_code=429)
        self.assertGreater(int(response["Retry-After"]), 0)
