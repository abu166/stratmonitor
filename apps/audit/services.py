from apps.core.ratelimit import client_ip

from .models import AuditLog


class AuditLogger:
    @staticmethod
    def record(action, subject, *, request=None, actor=None, changes=None):
        if actor is None and request is not None and request.user.is_authenticated:
            actor = request.user
        return AuditLog.objects.create(
            user=actor,
            action=action,
            subject_type=subject._meta.model_name,
            subject_id=str(subject.pk),
            changes=changes if changes is not None else {},
            ip=client_ip(request) if request is not None else None,
            user_agent=request.headers.get("User-Agent", "")[:1000] if request is not None else "",
        )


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
