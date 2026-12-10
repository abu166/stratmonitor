from django.db import models

from apps.core.models import TimestampedModel


class EventMessage(TimestampedModel):
    event = models.ForeignKey("plan.Event", on_delete=models.CASCADE, related_name="messages")
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True)
    body = models.TextField()

    class Meta:
        db_table = "event_messages"
        ordering = ("created_at", "pk")
        indexes = [models.Index(fields=["event", "-id"], name="chat_event_recent")]
