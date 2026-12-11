from datetime import date

from django.db import models
from django.utils.translation import gettext as _

from apps.core.enums import ExecutionStatus, ImportAction, ImportSource, ImportStatus
from apps.core.models import TimestampedModel


class ImportBatch(TimestampedModel):
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT)
    original_name = models.CharField(max_length=255)
    path = models.CharField(max_length=255)
    source_type = models.CharField(max_length=4, choices=ImportSource)
    status = models.CharField(max_length=12, choices=ImportStatus, default=ImportStatus.UPLOADED)
    headers = models.JSONField(default=list)
    mapping = models.JSONField(default=dict)
    summary = models.JSONField(default=dict)

    class Meta:
        db_table = "import_batches"
        constraints = [
            models.CheckConstraint(condition=models.Q(status__in=ImportStatus.values), name="import_valid_status"),
            models.CheckConstraint(condition=models.Q(source_type__in=ImportSource.values), name="import_valid_source"),
        ]


class ImportRow(TimestampedModel):
    import_batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="rows")
    row_number = models.PositiveIntegerField()
    raw = models.JSONField(default=dict)
    parsed = models.JSONField(default=dict)
    errors = models.JSONField(default=list)
    action = models.CharField(max_length=8, choices=ImportAction, default=ImportAction.SKIP)

    class Meta:
        db_table = "import_rows"
        ordering = ("row_number",)
        constraints = [
            models.UniqueConstraint(fields=["import_batch", "row_number"], name="import_batch_row_unique"),
            models.CheckConstraint(condition=models.Q(action__in=ImportAction.values), name="import_valid_row_action"),
        ]

    @property
    def actual_display(self):
        value = self.parsed.get("actual")
        if isinstance(value, bool):
            return _("Да") if value else _("Нет")
        return value if value is not None else "—"

    @property
    def deadline_display(self):
        value = self.parsed.get("deadline")
        return date.fromisoformat(value).strftime("%d.%m.%Y") if value else "—"

    @property
    def report_deadline_display(self):
        value = self.parsed.get("report_deadline")
        return date.fromisoformat(value).strftime("%d.%m.%Y") if value else "—"

    @property
    def status_display(self):
        value = self.parsed.get("status")
        return ExecutionStatus(value).label if value else ""


class ImportMapping(models.Model):
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE)
    signature = models.CharField(max_length=64)
    mapping = models.JSONField(default=dict)

    class Meta:
        db_table = "import_mappings"
        constraints = [models.UniqueConstraint(fields=["user", "signature"], name="import_mapping_owner_signature")]

    def __str__(self):
        return _("Сопоставление столбцов №%(id)s") % {"id": self.pk}
