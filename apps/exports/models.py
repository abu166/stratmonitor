from datetime import date

from django.db import models

from apps.core.enums import ExportFormat, JobStatus
from apps.core.models import TimestampedModel


class Export(TimestampedModel):
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="exports")
    format = models.CharField(max_length=4, choices=ExportFormat)
    filters = models.JSONField(default=dict)
    source_scope = models.JSONField(default=dict, editable=False)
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
    def has_source_scope(self):
        return isinstance(self.source_scope, dict) and all(
            isinstance(self.source_scope.get(name), list)
            and all(type(pk) is int and 0 < pk <= 2**63 - 1 for pk in self.source_scope[name])
            for name in ("events", "attachments")
        )

    @property
    def display_range(self):
        start, end = self.filters.get("start"), self.filters.get("end")
        if not start or not end:
            return "—"
        return " – ".join(date.fromisoformat(value).strftime("%d.%m.%Y") for value in (start, end))
