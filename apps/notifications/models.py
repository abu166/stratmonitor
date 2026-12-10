from django.db import models

from apps.core.models import TimestampedModel


class NotificationLog(models.Model):
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE)
    event_report = models.ForeignKey("reports.EventReport", on_delete=models.CASCADE)
    kind = models.CharField(max_length=80)
    sent_on = models.DateField()

    class Meta:
        db_table = "notification_logs"
        constraints = [models.UniqueConstraint(fields=["user", "event_report", "kind"], name="notification_log_unique")]


class Notification(TimestampedModel):
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=80)
    event = models.ForeignKey("plan.Event", on_delete=models.SET_NULL, null=True, blank=True)
    text = models.TextField()
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "notifications"
        ordering = ("-created_at", "-pk")
        indexes = [models.Index(fields=["user", "read_at"], name="notification_unread")]
