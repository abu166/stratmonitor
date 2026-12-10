from functools import partial

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext as _

from apps.core.jobs import enqueue, run_job

from .credentials import credential_token_generator
from .models import User


def queue_password_link(user):
    if not settings.PUBLIC_BASE_URL:
        raise ValidationError(_("Для отправки ссылки настройте PUBLIC_BASE_URL."))
    job = enqueue("send_password_link", {
        "user_id": user.pk, "credential_version": user.credential_version,
    }, eager=False)
    if settings.JOBS_EAGER:
        transaction.on_commit(partial(run_job, job.pk), robust=True)


def send_password_link_mail(user_id, credential_version=0):
    user = User.objects.filter(pk=user_id, is_active=True, credential_version=credential_version).first()
    if user is None:
        return
    if not settings.PUBLIC_BASE_URL:
        raise ValueError("PUBLIC_BASE_URL is required to send a password link.")
    context = {"recipient": user.get_full_name(), "url": password_setup_url(user)}
    delivered = send_mail(
        recipient_list=[user.email],
        subject=_("СтратМонитор · Установить пароль"),
        message=render_to_string("accounts/password_email.txt", context),
        html_message=render_to_string("accounts/password_email.html", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
    )
    if delivered != 1:
        raise RuntimeError("Mail backend did not deliver the message.")


def password_setup_url(user):
    path = reverse("accounts:set_password", kwargs={
        "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
        "token": credential_token_generator.make_token(user),
    })
    return f"{settings.PUBLIC_BASE_URL}{path}"
