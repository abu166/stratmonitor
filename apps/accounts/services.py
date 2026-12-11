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
from .permissions import can_manage_user


def queue_password_link(user, *, origin, actor=None):
    if not settings.PUBLIC_BASE_URL:
        raise ValidationError(_("Для отправки ссылки настройте PUBLIC_BASE_URL."))
    job = enqueue("send_password_link", {
        "user_id": user.pk, "credential_version": user.credential_version if user.pk else None,
        "origin": origin, "actor_id": actor.pk if actor is not None else None,
    }, eager=False)
    if settings.JOBS_EAGER:
        transaction.on_commit(partial(run_job, job.pk), robust=True)


def send_password_link_mail(user_id, credential_version=0, *, origin=None, actor_id=None):
    users = User.objects.in_bulk({pk for pk in (user_id, actor_id) if pk is not None})
    user = users.get(user_id)
    if user is None or not user.is_active or user.credential_version != credential_version:
        return
    if origin == "web":
        actor = users.get(actor_id)
        if actor is None or not can_manage_user(actor, user):
            return
    elif origin not in {"bootstrap_admin", "self_service"} or actor_id is not None:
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
