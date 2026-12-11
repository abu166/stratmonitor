from django.db.models import Exists, OuterRef, Prefetch, Q, prefetch_related_objects

from apps.plan.models import Event

from .models import PERSONAL_EVENT_REMINDER, WEEKLY_DIGEST, DigestEntry


def visible_notifications(user, *, include_digest_entries=True):
    events = Event.objects.visible_to(user)
    entries = DigestEntry.objects.filter(event__in=events)
    notifications = user.notifications.filter(
        Q(event__isnull=True) | Q(event__in=events),
        Q(personal_event__user=user) | (Q(personal_event__isnull=True) & ~Q(kind=PERSONAL_EVENT_REMINDER)),
        ~Q(kind=WEEKLY_DIGEST) | Exists(entries.filter(notification_id=OuterRef("pk"))),
    )
    return notifications.prefetch_related(digest_entries(user)) if include_digest_entries else notifications


def visible_digest_entries(user):
    return DigestEntry.objects.filter(event__in=Event.objects.visible_to(user))


def digest_entries(user, *, limit=None):
    entries = visible_digest_entries(user)
    if limit is not None:
        entries = entries[:limit]
    return Prefetch("digest_entries", queryset=entries, to_attr="visible_digest_entries")


def latest_notifications(user, notifications):
    latest = list(notifications[:10])
    digests = [item for item in latest if item.kind == WEEKLY_DIGEST]
    if digests:
        prefetch_related_objects(digests, digest_entries(user, limit=3))
    return latest


def can_mark_read(user, notification):
    return user.is_authenticated and user.is_active and notification.user_id == user.pk


def can_mark_all_read(user, obj=None):
    return user.is_authenticated and user.is_active
