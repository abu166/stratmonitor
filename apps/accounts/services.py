from functools import partial

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext as _

from apps.core.jobs import enqueue

from .models import User


def queue_password_link(user):
    if not settings.PUBLIC_BASE_URL:
        raise ValidationError(_("Для отправки ссылки настройте PUBLIC_BASE_URL."))
    transaction.on_commit(partial(enqueue, "send_password_link", {"user_id": user.pk}))


def send_password_link_mail(user_id):
    user = User.objects.filter(pk=user_id, is_active=True).first()
    if user is None:
        return
    if not settings.PUBLIC_BASE_URL:
        raise ValueError("PUBLIC_BASE_URL is required to send a password link.")
    path = reverse("accounts:set_password", kwargs={
        "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
        "token": default_token_generator.make_token(user),
    })
    context = {"recipient": user.get_full_name(), "url": f"{settings.PUBLIC_BASE_URL}{path}"}
    send_mail(
        recipient_list=[user.email],
        subject=_("СтратМонитор · Установить пароль"),
        message=render_to_string("accounts/password_email.txt", context),
        html_message=render_to_string("accounts/password_email.html", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
    )
