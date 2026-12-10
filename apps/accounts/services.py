from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext as _

from apps.core.jobs import enqueue


def queue_password_link(user, request):
    path = reverse("accounts:set_password", kwargs={
        "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
        "token": default_token_generator.make_token(user),
    })
    url = f"{settings.PUBLIC_BASE_URL}{path}" if settings.PUBLIC_BASE_URL else request.build_absolute_uri(path)
    context = {"recipient": user.get_full_name(), "url": url}
    payload = {
        "recipient_list": [user.email],
        "subject": _("СтратМонитор · Установить пароль"),
        "message": render_to_string("accounts/password_email.txt", context),
        "html_message": render_to_string("accounts/password_email.html", context),
        "from_email": settings.DEFAULT_FROM_EMAIL,
    }
    transaction.on_commit(lambda: enqueue("send_mail", payload))
