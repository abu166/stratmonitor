from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.utils import timezone
from django.contrib.auth.tokens import PasswordResetTokenGenerator


SESSION_CREDENTIAL_VERSION = "_auth_credential_version"
SESSION_STARTED_AT = "_auth_started_at"


def bind_credential_version(sender, request, user, **kwargs):
    request.session[SESSION_CREDENTIAL_VERSION] = user.credential_version
    now = timezone.now()
    request.session[SESSION_STARTED_AT] = now.timestamp()
    expire_session(request.session, now)


def session_deadline(started):
    return datetime.fromtimestamp(started, UTC) + timedelta(seconds=settings.SESSION_COOKIE_AGE)


def expire_session(session, now):
    absolute = session_deadline(session[SESSION_STARTED_AT])
    session.set_expiry(min(absolute, now + timedelta(seconds=settings.SESSION_IDLE_TIMEOUT)))


class CredentialTokenGenerator(PasswordResetTokenGenerator):
    def _make_hash_value(self, user, timestamp):
        return f"{super()._make_hash_value(user, timestamp)}:{user.credential_version}"


credential_token_generator = CredentialTokenGenerator()
