from django.db.models import Exists, OuterRef

from apps.core.authz import has_role
from apps.core.enums import Role
from apps.plan.models import Event
from apps.reports.models import Attachment

from .models import ExportAttachmentSource, ExportEventSource


def can_export(user, obj=None):
    return has_role(user, Role.DSK, Role.LEADERSHIP) and (obj is None or obj.user_id == user.pk)


def with_visible_sources(user, exports):
    if not can_export(user):
        return exports.none()
    events = Event.objects.visible_to(user)
    live_attachments = Attachment.objects.filter(pk=OuterRef("attachment_id"), deleted_at__isnull=True).filter(
        Exists(events.filter(pk=OuterRef("event_report__event_id"))),
    )
    invalid_attachments = ExportAttachmentSource.objects.filter(export_id=OuterRef("pk")).filter(
        ~Exists(live_attachments),
    )
    invalid_events = ExportEventSource.objects.filter(export_id=OuterRef("pk")).filter(
        ~Exists(events.filter(pk=OuterRef("event_id"))),
    )
    return exports.filter(
        ~Exists(invalid_events), ~Exists(invalid_attachments), user=user, sources_recorded=True,
    )
