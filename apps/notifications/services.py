from functools import partial
from html import unescape

from django.conf import settings
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.core.jobs import enqueue

from .models import Notification


@transaction.atomic
def notify(users, kind, event, text, *, mail=False, mandatory=False):
    recipients = list(User.objects.filter(is_active=True, pk__in={user.pk for user in users}))
    Notification.objects.bulk_create([
        Notification(user=user, kind=kind, event=event, text=text) for user in recipients
    ])
    if mail:
        path = reverse("plan:detail", args=[event.pk]) if event else reverse("calendar")
        for user in recipients:
            if mandatory or user.mail_optional:
                transaction.on_commit(partial(queue_mail, user.email, user.get_full_name(), text, path), robust=True)


def queue_mail(email, recipient, text, path):
    url = f"{settings.PUBLIC_BASE_URL}{path}" if settings.PUBLIC_BASE_URL else ""
    context = {"recipient": recipient, "text": text, "url": url}
    enqueue("send_mail", {
        "subject": _("СтратМонитор · Уведомление"),
        "message": unescape(render_to_string("notifications/email.txt", context)),
        "html_message": render_to_string("notifications/email.html", context),
        "from_email": settings.DEFAULT_FROM_EMAIL,
        "recipient_list": [email],
    })
