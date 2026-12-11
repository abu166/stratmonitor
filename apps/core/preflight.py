import os
import stat
from email.utils import parseaddr
from tempfile import TemporaryFile
from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import Error, Tags, Warning, register
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils.translation import gettext as _

from config.production import strong_secret


def valid_public_origin():
    try:
        url = urlsplit(settings.PUBLIC_BASE_URL)
        origin = f"https://{url.netloc}"
        return (url.scheme == "https" and url.hostname in settings.ALLOWED_HOSTS
                and origin == settings.PUBLIC_BASE_URL and origin in settings.CSRF_TRUSTED_ORIGINS
                and not url.username and "@" not in url.netloc
                and (url.port is None or url.port > 0))
    except ValueError:
        return False


def valid_mail_settings():
    try:
        sender = parseaddr(settings.DEFAULT_FROM_EMAIL)[1]
        validate_email(sender)
    except (ValidationError, ValueError):
        return False
    return (
        settings.EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend"
        and bool(settings.EMAIL_HOST.strip()) and not sender.lower().endswith("@stratmonitor.test")
        and 0 < settings.EMAIL_PORT <= 65535 and settings.EMAIL_TIMEOUT > 0
        and bool(settings.EMAIL_HOST_USER) == bool(settings.EMAIL_HOST_PASSWORD)
        and not (settings.EMAIL_USE_TLS and settings.EMAIL_USE_SSL)
    )


def valid_storage():
    root = settings.STORAGE_PRIVATE_ROOT
    try:
        if (not stat.S_ISDIR(root.lstat().st_mode) or stat.S_IMODE(root.stat().st_mode) != 0o700
                or not os.access(root, os.W_OK | os.X_OK)):
            return False
        with TemporaryFile(dir=root):
            return True
    except OSError:
        return False


@register(Tags.security, deploy=True)
def production_checks(app_configs=None, **kwargs):
    conditions = (
        (not settings.DEBUG, _("Отключите DEBUG в рабочей среде.")),
        (strong_secret(settings.SECRET_KEY), _("Задайте сгенерированный ключ SECRET_KEY длиной не менее 50 символов.")),
        (settings.DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql",
         _("Настройте PostgreSQL для рабочей среды.")),
        (valid_public_origin(), _("Укажите HTTPS-адрес PUBLIC_BASE_URL и согласуйте ALLOWED_HOSTS и CSRF_TRUSTED_ORIGINS.")),
        (valid_mail_settings(), _("Проверьте настройки SMTP и адрес отправителя DEFAULT_FROM_EMAIL.")),
        (valid_storage(), _("Подготовьте доступный для записи каталог storage/private с правами 0700.")),
    )
    issues = [Error(message, id=f"stratmonitor.E{index:03}") for index, (ok, message) in enumerate(conditions, 1) if not ok]
    if not settings.DEBUG:
        if not settings.TRUST_PROXY_CLIENT_IP:
            issues.append(Warning(
                _("За поставляемым nginx задайте TRUST_PROXY_CLIENT_IP=True, чтобы различать IP-адреса клиентов."),
                id="stratmonitor.W001",
            ))
        if not settings.SECURE_PROXY_SSL_HEADER:
            issues.append(Warning(
                _("За поставляемым nginx задайте TRUST_PROXY_HTTPS=True, чтобы Django распознавал HTTPS."),
                id="stratmonitor.W002",
            ))
    return issues
