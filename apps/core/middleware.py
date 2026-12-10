from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model, logout


class EnsureUserIsActive:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        session_user_id = request.session.get(SESSION_KEY)
        if session_user_id and (
            (user.is_authenticated and not user.is_active)
            or (not user.is_authenticated and get_user_model().objects.filter(
                pk=session_user_id, is_active=False,
            ).exists())
        ):
            logout(request)
        return self.get_response(request)


class SecurityHeadersMiddleware:
    headers = {
        "Content-Security-Policy": (
            "default-src 'self'; script-src 'self' 'unsafe-eval'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
        ),
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        for name, value in self.headers.items():
            response.headers[name] = value
        if settings.DEBUG or not request.is_secure():
            response.headers.pop("Strict-Transport-Security", None)
        return response
