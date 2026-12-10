from functools import partial
from html import unescape

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.core.jobs import enqueue

from .models import DigestEntry, Notification
from .permissions import visible_notifications


@transaction.atomic
def notify(users, kind, event, text, *, mail=False, mandatory=False, personal_event=None, digest_entries=()):
    recipients = list(User.objects.filter(is_active=True, pk__in={user.pk for user in users}))
    notifications = Notification.objects.bulk_create([
        Notification(user=user, kind=kind, event=event, text=text, personal_event=personal_event)
        for user in recipients
    ])
    if digest_entries:
        DigestEntry.objects.bulk_create([
            DigestEntry(notification=notification, event_id=event_id, text=line)
            for notification in notifications for event_id, line in digest_entries
        ])
    for notification in notifications:
        if mail and (mandatory or notification.user.mail_optional):
            payload = {"user_id": notification.user_id, "notification_id": notification.pk}
            transaction.on_commit(partial(enqueue, "send_mail", payload), robust=True)


def send_notification_mail(user_id, notification_id):
    user = User.objects.filter(pk=user_id, is_active=True).first()
    if user is None:
        return
    notification = visible_notifications(user).filter(pk=notification_id).first()
    if notification is None:
        return
    path = reverse("plan:detail", args=[notification.event_id]) if notification.event_id else reverse("calendar")
    url = f"{settings.PUBLIC_BASE_URL}{path}" if settings.PUBLIC_BASE_URL else ""
    context = {"recipient": user.get_full_name(), "text": notification.display_text, "url": url}
    send_mail(
        subject=_("СтратМонитор · Уведомление"),
        message=unescape(render_to_string("notifications/email.txt", context)),
        html_message=render_to_string("notifications/email.html", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
    )
