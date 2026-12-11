from django.db import models
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.core.models import TimestampedModel
from apps.plan.navigation import card_url

WEEKLY_DIGEST = "WeeklyDigest"
PERSONAL_EVENT_REMINDER = "PersonalEventReminder"


class NotificationLog(models.Model):
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT)
    event_report = models.ForeignKey("reports.EventReport", on_delete=models.CASCADE)
    kind = models.CharField(max_length=80)
    sent_on = models.DateField()

    class Meta:
        db_table = "notification_logs"
        constraints = [models.UniqueConstraint(fields=["user", "event_report", "kind"], name="notification_log_unique")]

    def __str__(self):
        return _("Уведомление по отчёту №%(report)s") % {"report": self.event_report_id}


class Notification(TimestampedModel):
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="notifications")
    kind = models.CharField(max_length=80)
    event = models.ForeignKey("plan.Event", on_delete=models.CASCADE, null=True, blank=True)
    period = models.ForeignKey("reports.ReportingPeriod", on_delete=models.SET_NULL, null=True, blank=True)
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

    def __str__(self):
        return _("Уведомление №%(id)s") % {"id": self.pk}

    @property
    def target_url(self):
        if self.personal_event_id:
            return reverse("personal:detail", args=[self.personal_event_id])
        if self.event_id:
            return card_url(self.event_id, self.period_id, fragment="review" if self.kind == "ReportSubmitted" else "")
        return ""


class DigestEntry(models.Model):
    notification = models.ForeignKey(Notification, on_delete=models.CASCADE, related_name="digest_entries")
    event = models.ForeignKey("plan.Event", on_delete=models.CASCADE)
    period = models.ForeignKey("reports.ReportingPeriod", on_delete=models.SET_NULL, null=True, blank=True)
    text = models.TextField()

    class Meta:
        db_table = "notification_digest_entries"
        ordering = ("pk",)

    def __str__(self):
        return _("Строка сводки по мероприятию №%(event)s") % {"event": self.event_id}

    @property
    def target_url(self):
        return card_url(self.event_id, self.period_id)


class WeeklyDigestMarker(models.Model):
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE)
    week_start = models.DateField()

    class Meta:
        db_table = "weekly_digest_markers"
        constraints = [models.UniqueConstraint(fields=["user", "week_start"], name="weekly_digest_user_week_unique")]

    def __str__(self):
        return _("Еженедельная сводка от %(date)s для пользователя №%(user)s") % {
            "date": self.week_start.strftime("%d.%m.%Y") if self.week_start else "—",
            "user": self.user_id,
        }
