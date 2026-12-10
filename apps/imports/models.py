from django.db import models

from apps.core.enums import ImportAction, ImportSource, ImportStatus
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
        constraints = [models.UniqueConstraint(fields=["import_batch", "row_number"], name="import_batch_row_unique")]
