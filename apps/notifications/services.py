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
from apps.core.locking import for_update
from apps.core.system_settings import current_settings

from .models import DigestEntry, Notification
from .permissions import visible_notifications


logger = logging.getLogger(__name__)


@transaction.atomic
def notify(users, kind, event, text, *, mail=False, mandatory=False, personal_event=None, period=None,
           digest_entries=()):
    recipients = list(User.objects.filter(is_active=True, pk__in={user.pk for user in users}))
    default = False
    if mail and not mandatory and any(user.mail_optional is None for user in recipients):
        default = current_settings().mail_optional_default
    notifications = Notification.objects.bulk_create([
        Notification(
            user=user, kind=kind, event=event, period=period, text=text, personal_event=personal_event,
            mail_mandatory=mandatory if mail and (mandatory or optional_mail_enabled(user, default)) else None,
        )
        for user in recipients
    ])
    if digest_entries:
        DigestEntry.objects.bulk_create([
            DigestEntry(notification=notification, event_id=event_id, period_id=period_id, text=line)
            for notification in notifications for event_id, period_id, line in digest_entries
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
            logger.error("mail_enqueue_failed", extra={"event": "mail_enqueue_failed"})


@transaction.atomic
def enqueue_notification_mail(pk):
    notification = for_update(Notification.objects.filter(
        pk=pk, mail_mandatory__isnull=False, mail_job__isnull=True,
    )).first()
    if notification is None:
        return None
    job = enqueue("send_mail", {
        "user_id": notification.user_id, "notification_id": pk, "mandatory": notification.mail_mandatory,
    }, eager=False)
    notification.mail_job = job
    notification.save(update_fields=["mail_job"])
    return job


def optional_mail_enabled(user, default=None):
    if user.mail_optional is not None:
        return user.mail_optional
    return current_settings().mail_optional_default if default is None else default


def send_notification_mail(user_id, notification_id, mandatory=False):
    user = User.objects.filter(pk=user_id, is_active=True).first()
    if user is None or (not mandatory and not optional_mail_enabled(user)):
        return
    notification = visible_notifications(user).filter(pk=notification_id).first()
    if notification is None:
        return
    base = settings.PUBLIC_BASE_URL
    path = notification.target_url or reverse("calendar")
    entries = [{"text": entry.text, "url": f"{base}{entry.target_url}" if base else ""}
               for entry in notification.visible_digest_entries]
    context = {"recipient": user.get_full_name(), "text": notification.text, "entries": entries,
               "url": f"{base}{path}" if base and not entries else ""}
    if base and not mandatory:
        context["preferences_url"] = f'{base}{reverse("accounts:profile")}'
    delivered = send_mail(
        subject=_("СтратМонитор · Уведомление"),
        message=unescape(render_to_string("notifications/email.txt", context)),
        html_message=render_to_string("notifications/email.html", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
    )
    if delivered != 1:
        raise RuntimeError("Mail backend did not deliver the message.")
