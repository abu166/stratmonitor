from django.db import models

from apps.core.models import TimestampedModel

WEEKLY_DIGEST = "WeeklyDigest"
PERSONAL_EVENT_REMINDER = "PersonalEventReminder"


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
    event = models.ForeignKey("plan.Event", on_delete=models.CASCADE, null=True, blank=True)
    personal_event = models.ForeignKey("calendar_app.PersonalEvent", on_delete=models.CASCADE, null=True, blank=True)
    text = models.TextField()
    read_at = models.DateTimeField(null=True, blank=True)
    mail_mandatory = models.BooleanField(null=True, blank=True)
    mail_job = models.OneToOneField("core.Job", on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        db_table = "notifications"
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(fields=["user", "read_at"], name="notification_unread"),
            models.Index(fields=["user", "-created_at", "-id"], name="notification_recent"),
        ]

    @property
    def display_text(self):
        return "\n".join([self.text, *(entry.text for entry in getattr(self, "visible_digest_entries", ()))])


class DigestEntry(models.Model):
    notification = models.ForeignKey(Notification, on_delete=models.CASCADE, related_name="digest_entries")
    event = models.ForeignKey("plan.Event", on_delete=models.CASCADE)
    text = models.TextField()

    class Meta:
        db_table = "notification_digest_entries"
        ordering = ("pk",)
