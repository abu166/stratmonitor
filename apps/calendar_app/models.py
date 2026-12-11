from django.db import models
from django.db.models import F, Q

from apps.core.models import RevisionedModel, TimestampedModel


class PersonalEvent(TimestampedModel, RevisionedModel):
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="personal_events")
    title = models.CharField(max_length=255)
    notes = models.TextField(blank=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True, blank=True)
    remind_at = models.DateTimeField(null=True, blank=True)
    reminded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "personal_events"
        constraints = [models.CheckConstraint(
            condition=Q(ends_at__isnull=True) | Q(ends_at__gte=F("starts_at")), name="personal_event_date_order",
        )]
