from django.db.models import Exists, OuterRef, Prefetch, Q

from apps.plan.models import Event

from .models import PERSONAL_EVENT_REMINDER, WEEKLY_DIGEST, DigestEntry


def visible_notifications(user):
    events = Event.objects.visible_to(user)
    entries = DigestEntry.objects.filter(event__in=events)
    return user.notifications.filter(
        Q(event__isnull=True) | Q(event__in=events),
        Q(personal_event__user=user) | (Q(personal_event__isnull=True) & ~Q(kind=PERSONAL_EVENT_REMINDER)),
        ~Q(kind=WEEKLY_DIGEST) | Exists(entries.filter(notification_id=OuterRef("pk"))),
    ).prefetch_related(Prefetch("digest_entries", queryset=entries, to_attr="visible_digest_entries"))


def can_mark_read(user, notification):
    return user.is_authenticated and user.is_active and notification.user_id == user.pk


def can_mark_all_read(user, obj=None):
    return user.is_authenticated and user.is_active
