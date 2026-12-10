from django.conf import settings
from django.contrib.auth import SESSION_KEY, logout

from apps.accounts.credentials import SESSION_CREDENTIAL_VERSION


class EnsureUserIsActive:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        session_user_id = request.session.get(SESSION_KEY)
        if session_user_id:
            user = request.user
            if (not user.is_authenticated or not user.is_active
                    or request.session.get(SESSION_CREDENTIAL_VERSION) != user.credential_version):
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
