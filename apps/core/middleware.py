import logging
import re
from time import monotonic
from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import SESSION_KEY, logout
from django.utils import timezone

from apps.accounts.credentials import (
    SESSION_CREDENTIAL_VERSION, SESSION_STARTED_AT, expire_session, session_deadline,
)

from .health import PROBE_PATHS


class EnsureUserIsActive:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info in PROBE_PATHS:
            return self.get_response(request)
        session_user_id = request.session.get(SESSION_KEY)
        if session_user_id:
            user = request.user
            if (not user.is_authenticated or not user.is_active
                    or request.session.get(SESSION_CREDENTIAL_VERSION) != user.credential_version):
                logout(request)
        return self.get_response(request)


class SecurityHeadersMiddleware:
    headers: ClassVar[dict[str, str]] = {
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


class SessionLifetimeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info in PROBE_PATHS or not request.session.get(SESSION_KEY):
            return self.get_response(request)
        now = timezone.now()
        started = request.session.get(SESSION_STARTED_AT)
        idle_until = request.session.get_expiry_date()
        if started is None or now >= min(idle_until, session_deadline(started)):
            logout(request)
            return self.get_response(request)
        response = self.get_response(request)
        match = request.resolver_match
        if (request.session.get(SESSION_KEY) and response.status_code < 400 and match
                and match.view_name != "plan:chat:updates"):
            expire_session(request.session, now)
        return response


class RequestLogMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = request.headers.get("X-Request-ID", "")
        request.request_id = request_id if re.fullmatch(r"[0-9a-f]{32}", request_id) else uuid4().hex
        started = monotonic()
        response = self.get_response(request)
        response["X-Request-ID"] = request.request_id
        match = request.resolver_match
        level = logging.ERROR if response.status_code >= 500 else logging.INFO
        if request.path_info not in PROBE_PATHS or level == logging.ERROR:
            logging.getLogger("apps.core.request").log(level, "http_request", extra={
                "event": "http_request", "request_id": request.request_id,
                "route": match.view_name if match else None, "status_code": response.status_code,
                "duration_ms": round((monotonic() - started) * 1000, 2),
            })
        return response
