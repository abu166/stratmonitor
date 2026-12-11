from django.db import transaction

from apps.accounts.models import User
from apps.core.ratelimit import client_ip

from apps.plan.models import Event

from .models import AuditLog, EventAuditLink


class AuditLogger:
    @staticmethod
    @transaction.atomic
    def record(action, subject, *, request=None, actor=None, changes=None):
        if actor is None and request is not None and request.user.is_authenticated:
            actor = request.user
        changes = changes if changes is not None else {}
        if isinstance(subject, User) and "phone_mobile" in changes:
            changes = changes.copy()
            mobile = changes.pop("phone_mobile")
            changes["phone_mobile_changed"] = (
                (mobile.get("before") or "") != (mobile.get("after") or "")
                if isinstance(mobile, dict) else bool(mobile)
            )
        entry = AuditLog.objects.create(
            user=actor,
            action=action,
            subject_type=subject._meta.model_name,
            subject_id=str(subject.pk) if subject.pk is not None else "",
            changes=changes,
            ip=client_ip(request) if request is not None else None,
            user_agent=request.headers.get("User-Agent", "")[:1000] if request is not None else "",
        )

        event_ids = set()
        if isinstance(subject, Event):
            event_ids.add(subject.pk)
        event_id = entry.changes.get("event_id") if isinstance(entry.changes, dict) else None
        if (type(event_id) in (int, float) and 0 < event_id <= 2**63 - 1
                and event_id == int(event_id) and event_id not in event_ids):
            event_ids.update(Event.objects.filter(pk=int(event_id)).values_list("pk", flat=True))
        if event_ids:
            EventAuditLink.objects.bulk_create([
                EventAuditLink(event_id=pk, audit=entry, created_at=entry.created_at) for pk in event_ids
            ])
        return entry


def snapshot(instance, names):
    return {
        name: getattr(instance, instance._meta.get_field(name).attname)
        for name in names
    }


def changes_between(before, after):
    return {
        name: {"before": before.get(name), "after": value}
        for name, value in after.items()
        if before.get(name) != value
    }
