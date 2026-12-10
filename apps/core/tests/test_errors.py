from django.core.exceptions import BadRequest
from django.test import Client, TestCase, override_settings
from django.urls import path, reverse

from config.urls import urlpatterns as app_routes

from apps.core.middleware import SecurityHeadersMiddleware

from .factories import make_user


def bad_request(request):
    raise BadRequest("Private bad request detail")


def server_error(request):
    raise RuntimeError("Private server error detail")


urlpatterns = [
    *app_routes,
    path("test-errors/bad-request/", bad_request),
    path("test-errors/server-error/", server_error),
]


@override_settings(DEBUG=False, ROOT_URLCONF=__name__)
class ErrorPageTests(TestCase):
    def test_russian_http_errors_keep_status_and_style(self):
        client = Client(raise_request_exception=False)
        client.force_login(make_user())
        for url, code, label, template in (
            ("/test-errors/bad-request/", 400, "Некорректный запрос", "400.html"),
            (reverse("adminpanel:settings"), 403, "Доступ запрещён", "403.html"),
            ("/net-takoi-stranitsy/", 404, "Страница не найдена", "404.html"),
            ("/test-errors/server-error/", 500, "Ошибка сервера", "500.html"),
        ):
            with self.subTest(status=code), self.assertLogs("django.request", level="WARNING"):
                response = client.get(url, secure=True)
                self.assertContains(response, f"<h1>{label}</h1>", status_code=code)
                self.assertContains(response, "/static/dist/app.css", status_code=code)
                self.assertNotContains(response, "Private", status_code=code)
                self.assertTemplateUsed(response, template)
                self.assert_security_headers(response)

    def test_csrf_rejection_has_russian_recovery_text_and_status(self):
        csrf = Client(enforce_csrf_checks=True)
        response = csrf.post(reverse("accounts:login"), secure=True)
        self.assertContains(response, "<h1>Не удалось подтвердить запрос</h1>", status_code=403)
        self.assertContains(response, "Обновите страницу и отправьте форму снова.", status_code=403)
        self.assertTemplateUsed(response, "errors/csrf.html")
        self.assert_security_headers(response)

    def assert_security_headers(self, response):
        for name, value in SecurityHeadersMiddleware.headers.items():
            self.assertEqual(response[name], value, name)
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
