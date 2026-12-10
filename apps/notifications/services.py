import logging
from html import unescape

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.core.jobs import enqueue, run_job

from .models import DigestEntry, Notification
from .permissions import visible_notifications


logger = logging.getLogger(__name__)


@transaction.atomic
def notify(users, kind, event, text, *, mail=False, mandatory=False, personal_event=None, digest_entries=()):
    recipients = list(User.objects.filter(is_active=True, pk__in={user.pk for user in users}))
    notifications = Notification.objects.bulk_create([
        Notification(
            user=user, kind=kind, event=event, text=text, personal_event=personal_event,
            mail_mandatory=mandatory if mail and (mandatory or user.mail_optional) else None,
        )
        for user in recipients
    ])
    if digest_entries:
        DigestEntry.objects.bulk_create([
            DigestEntry(notification=notification, event_id=event_id, text=line)
            for notification in notifications for event_id, line in digest_entries
        ])
    pending = [notification.pk for notification in notifications if notification.mail_mandatory is not None]
    if pending:
        transaction.on_commit(lambda: enqueue_pending_mail(pending), robust=True)


def enqueue_pending_mail(ids=None):
    pending = Notification.objects.filter(mail_job__isnull=True, mail_mandatory__isnull=False)
    if ids is not None:
        pending = pending.filter(pk__in=ids)
    for pk in list(pending.order_by("pk").values_list("pk", flat=True)):
        try:
            job = enqueue_notification_mail(pk)
            if job and settings.JOBS_EAGER:
                run_job(job.pk)
        except Exception:
            logger.exception("Не удалось поставить письмо в очередь для уведомления %s", pk)


@transaction.atomic
def enqueue_notification_mail(pk):
    notification = Notification.objects.select_for_update().filter(
        pk=pk, mail_mandatory__isnull=False, mail_job__isnull=True,
    ).first()
    if notification is None:
        return None
    job = enqueue("send_mail", {
        "user_id": notification.user_id, "notification_id": pk, "mandatory": notification.mail_mandatory,
    }, eager=False)
    notification.mail_job = job
    notification.save(update_fields=["mail_job"])
    return job


def send_notification_mail(user_id, notification_id, mandatory=False):
    user = User.objects.filter(pk=user_id, is_active=True).first()
    if user is None or (not mandatory and not user.mail_optional):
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
