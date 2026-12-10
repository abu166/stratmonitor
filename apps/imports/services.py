from collections import Counter
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from apps.core.authz import authorize
from apps.core.enums import ImportStatus
from apps.core.pagination import paginate
from apps.plan.models import Event

from .mapping import ImportMapper
from .models import ImportBatch, ImportRow
from .permissions import can_import
from .preview import ImportPreview, unavailable_row
from .readers import open_reader


def upload_batch(user, upload):
    authorize(user, can_import)
    with open_reader(upload.file, upload.extension) as (reader, source):
        if not reader.choices(source):
            raise ValidationError(_("В документе нет листов или таблиц."))
    relative = Path("imports") / str(user.pk) / f"{uuid4()}.{upload.extension}"
    path = settings.STORAGE_PRIVATE_ROOT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as output:
            for chunk in upload.file.chunks():
                output.write(chunk)
        return ImportBatch.objects.create(user=user, original_name=upload.name, path=relative.as_posix(),
                                          source_type=upload.extension)
    except Exception:
        path.unlink(missing_ok=True)
        raise


@transaction.atomic
def save_preview(user, batch, table, index, data, mapping):
    batch = ImportBatch.objects.select_for_update().get(pk=batch.pk, user=user)
    authorize(user, can_import, batch)
    if batch.status == ImportStatus.COMMITTED:
        raise ValidationError(_("Этот импорт уже применён."))
    plan, period = data["plan"], data["period"]
    source_rows = [(number, {key: values[column] if column < len(values) else "" for key, column in mapping.items()})
                   for number, values in table.rows]
    rows = ImportPreview(user, plan, period).rows(source_rows)
    if not rows:
        raise ValidationError(_("Выбранная таблица не содержит строк данных."))
    batch.rows.all().delete()
    for row in rows:
        row.import_batch = batch
    ImportRow.objects.bulk_create(rows)
    batch.headers = table.headers
    batch.mapping = mapping
    batch.status = ImportStatus.PREVIEWED
    batch.summary = {
        "plan": plan.pk, "period": period.pk, "table": index, "preview_key": str(uuid4()),
        **Counter(row.action for row in rows),
    }
    batch.save(update_fields=["headers", "mapping", "status", "summary", "updated_at"])
    ImportMapper(table.headers).remember(user, mapping)


def preview_page(request, batch):
    page = paginate(request, batch.rows.all())
    rows = list(page)
    visible = Event.objects.visible_to(request.user)
    source_ids = {row.parsed["event"] for row in rows if row.parsed.get("event")}
    hidden_ids = source_ids.difference(visible.filter(pk__in=source_ids).values_list("pk", flat=True))
    codes = {row.raw["code"] for row in rows if row.raw.get("code")}
    unavailable_codes = set(Event.objects.filter(
        strategic_plan_id=batch.summary.get("plan"), code__in=codes,
    ).exclude(pk__in=visible).values_list("code", flat=True))
    page.object_list = [
        unavailable_row(row.row_number, row.raw)
        if row.parsed.get("event") in hidden_ids or row.raw.get("code") in unavailable_codes
        else row for row in rows
    ]
    return page
