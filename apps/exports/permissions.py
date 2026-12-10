from itertools import batched

from apps.core.authz import has_role
from apps.core.enums import Role
from apps.plan.models import Event
from apps.reports.models import Attachment


def can_export(user, obj=None):
    return has_role(user, Role.DSK, Role.LEADERSHIP) and (obj is None or obj.user_id == user.pk)


def export_sources_visible(user, export):
    if not export.has_source_scope:
        return False
    events = Event.objects.visible_to(user)
    attachments = Attachment.objects.filter(deleted_at__isnull=True, event_report__event__in=events)
    return all(
        queryset.filter(pk__in=ids).count() == len(ids)
        for name, queryset in (("events", events), ("attachments", attachments))
        for ids in batched(export.source_scope[name], 500)
    )
