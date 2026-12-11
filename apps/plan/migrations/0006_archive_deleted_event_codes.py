from itertools import batched
from uuid import uuid4

from django.db import migrations, models


PREFIX = "~archived:"


def archive_deleted_codes(apps, schema_editor):
    events = apps.get_model("plan", "Event").objects.using(schema_editor.connection.alias)
    deleted = events.filter(deleted_at__isnull=False).order_by("pk").only("pk", "code")
    for batch in batched(deleted.iterator(chunk_size=200), 200):
        candidates = {row.pk: f"{PREFIX}{row.pk}" for row in batch}
        reserved = set(events.filter(code__in=candidates.values()).values_list("code", flat=True))
        for row in batch:
            row.archived_code, row.code = row.code, candidates[row.pk]
            while row.code in reserved:
                row.code = f"{PREFIX}{uuid4().hex}"
                if not events.filter(code=row.code).exists():
                    break
        events.bulk_update(batch, ["code", "archived_code"])


class Migration(migrations.Migration):
    dependencies = [("plan", "0005_alter_eventassignee_is_lead")]

    operations = [
        migrations.AddField(
            model_name="event", name="archived_code",
            field=models.CharField(editable=False, max_length=50, null=True),
        ),
        migrations.RunPython(archive_deleted_codes),
        migrations.AddConstraint(
            model_name="event",
            constraint=models.CheckConstraint(
                condition=models.Q(deleted_at__isnull=True, archived_code__isnull=True)
                | models.Q(deleted_at__isnull=False, archived_code__isnull=False, code__startswith=PREFIX),
                name="event_archive_code_valid",
            ),
        ),
    ]
