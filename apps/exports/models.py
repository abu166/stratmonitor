from datetime import date

from django.db import models

from apps.core.enums import ExportFormat, JobStatus
from apps.core.models import TimestampedModel


class Export(TimestampedModel):
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="exports")
    format = models.CharField(max_length=4, choices=ExportFormat)
    filters = models.JSONField(default=dict)
    sources_recorded = models.BooleanField(default=False, editable=False)
    status = models.CharField(max_length=12, choices=JobStatus, default=JobStatus.QUEUED)
    path = models.CharField(max_length=255, blank=True)
    error = models.TextField(blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "exports"
        constraints = [
            models.CheckConstraint(condition=models.Q(status__in=JobStatus.values), name="export_valid_status"),
            models.CheckConstraint(condition=models.Q(format__in=ExportFormat.values), name="export_valid_format"),
        ]

    @property
    def is_complete(self):
        return self.status == JobStatus.DONE

    @property
    def display_range(self):
        start, end = self.filters.get("start"), self.filters.get("end")
        if not start or not end:
            return "—"
        return " – ".join(date.fromisoformat(value).strftime("%d.%m.%Y") for value in (start, end))


class ExportEventSource(models.Model):
    export = models.ForeignKey(Export, on_delete=models.CASCADE, related_name="event_sources")
    event_id = models.PositiveBigIntegerField()

    class Meta:
        db_table = "export_event_sources"
        constraints = [models.UniqueConstraint(fields=["export", "event_id"], name="export_event_source_unique")]


class ExportAttachmentSource(models.Model):
    export = models.ForeignKey(Export, on_delete=models.CASCADE, related_name="attachment_sources")
    attachment_id = models.PositiveBigIntegerField()

    class Meta:
        db_table = "export_attachment_sources"
        constraints = [models.UniqueConstraint(fields=["export", "attachment_id"], name="export_attachment_source_unique")]
