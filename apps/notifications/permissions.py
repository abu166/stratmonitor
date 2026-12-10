from django.db.models import Q

from apps.plan.models import Event


def visible_notifications(user):
    return user.notifications.filter(Q(event__isnull=True) | Q(event__in=Event.objects.visible_to(user)))


def can_mark_read(user, notification):
    return user.is_authenticated and user.is_active and notification.user_id == user.pk


def can_mark_all_read(user, obj=None):
    return user.is_authenticated and user.is_active
