from itertools import batched

from apps.core.authz import has_role
from apps.core.enums import Role
from apps.plan.models import Event
from apps.reports.models import Attachment


def can_export(user, obj=None):
    return has_role(user, Role.DSK, Role.LEADERSHIP) and (obj is None or obj.user_id == user.pk)


def exports_with_visible_sources(user, exports):
    exports = [export for export in exports if can_export(user, export) and export.has_source_scope]
    events = Event.objects.visible_to(user)
    attachments = Attachment.objects.filter(deleted_at__isnull=True, event_report__event__in=events)
    visible = {}
    for name, queryset in (("events", events), ("attachments", attachments)):
        requested = {pk for export in exports for pk in export.source_scope[name]}
        visible[name] = {
            pk for ids in batched(sorted(requested), 500)
            for pk in queryset.filter(pk__in=ids).values_list("pk", flat=True)
        }
    return {
        export.pk for export in exports
        if all(ids.issuperset(export.source_scope[name]) for name, ids in visible.items())
    }
