from collections import Counter
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.authz import authorize
from apps.core.enums import ImportSource, ImportStatus, Role
from apps.core.locking import for_update, lock_users
from apps.core.pagination import paginate
from apps.core.private_files import open_private, private_directory
from apps.plan.models import Event, StrategicPlan
from apps.reports.exchange import COLUMNS
from apps.reports.models import ReportingPeriod

from .exchange import ExchangePreview, exchange_sheet
from .mapping import ImportMapper, serial_column
from .models import ImportBatch, ImportRow
from .permissions import can_import
from .preview import ImportPreview, unavailable_row
from .readers import GeneralNumber, PercentageCell, batch_reader, open_reader


def owned_batch(request, pk):
    batch = get_object_or_404(ImportBatch, pk=pk, user=request.user)
    authorize(request.user, can_import, batch)
    return batch


def upload_batch(user, upload):
    authorize(user, can_import)
    with open_reader(upload.file, upload.extension) as (reader, source):
        index = exchange_sheet(reader, source)
        choices = reader.choices(source)
        if index is None and application_form(upload.name, choices):
            raise ValidationError(_("Этот файл — форма заявки, а не реестр мероприятий"))
        if not choices:
            raise ValidationError(_("В документе нет листов или таблиц."))
    relative = Path("imports") / str(user.pk) / f"{uuid4()}.{upload.extension}"
    path = settings.STORAGE_PRIVATE_ROOT / relative
    private_directory(path.parent)
    try:
        with open_private(path) as output:
            for chunk in upload.file.chunks():
                output.write(chunk)
        exchange = index is not None
        return ImportBatch.objects.create(
            user=user, original_name=upload.name, path=relative.as_posix(), source_type=upload.extension,
            status=ImportStatus.MAPPED if exchange else ImportStatus.UPLOADED,
            headers=list(map(str, COLUMNS.values())) if exchange else [],
            mapping={field: column for column, field in enumerate(COLUMNS)} if exchange else {},
            summary={"exchange": True, "table": index, "mapping_key": str(uuid4()), "header_row": 1} if exchange else {},
        )
    except Exception:
        path.unlink(missing_ok=True)
        raise


def application_form(filename, choices):
    stem = Path(filename).stem.casefold().replace("_", " ")
    known_sheets = ("общие сведения", "декомпозиция процесса", "требования к модулю")
    return stem.startswith("форма заявки") or all(
        any(label in str(title).casefold() for _, title in choices) for label in known_sheets
    )


@transaction.atomic
def save_mapping(user, batch, headers, index, data, mapping, *, queue_preview=None, header_row=None):
    batch = for_update(ImportBatch.objects.all()).get(pk=batch.pk, user=user)
    authorize(user, can_import, batch)
    if batch.status == ImportStatus.COMMITTED:
        raise ValidationError(_("Этот импорт уже применён."))
    batch.headers = headers
    batch.mapping = mapping
    batch.status = ImportStatus.MAPPED
    batch.summary = {
        "plan": data["plan"].pk, "period": data["period"].pk, "table": index, "mapping_key": str(uuid4()),
    }
    if header_row is not None:
        batch.summary["header_row"] = header_row
    if queue_preview is not None:
        batch.summary["queue_preview"] = queue_preview
    batch.save(update_fields=["headers", "mapping", "status", "summary", "updated_at"])
    ImportMapper(headers).remember(user, mapping)


def mapped_row(values, mapping, *, serial_code=False):
    raw, percentage_fields = {}, []
    for field, column in mapping.items():
        value = values[column] if column < len(values) else ""
        if isinstance(value, PercentageCell):
            percentage_fields.append(field)
            value = value.value
        if isinstance(value, GeneralNumber):
            value = value.date if field in {"deadline", "report_deadline"} else value.value
        raw[field] = value
    if percentage_fields:
        raw["_excel_percent"] = percentage_fields
    if serial_code:
        raw["_serial_code"] = True
    return raw


def record_failure(batch, expected_status, revision_field, revision, message):
    ImportBatch.objects.filter(
        pk=batch.pk, user_id=batch.user_id, status=expected_status, **{f"summary__{revision_field}": revision},
    ).update(status=ImportStatus.FAILED, summary=batch.summary | {"error": str(message)[:1000]},
             updated_at=timezone.now())


def check_mapping(user, batch, mapping_key):
    authorize(user, can_import, batch)
    if batch.status != ImportStatus.MAPPED or batch.summary.get("mapping_key") != str(mapping_key):
        raise ValidationError(_("Сопоставление изменилось. Откройте его заново."))


def read_preview_table(batch, *, stop_after=None):
    with batch_reader(batch) as (reader, source):
        options = {"header_row": batch.summary.get("header_row")}
        if batch.source_type == ImportSource.XLSX:
            options["exchange"] = batch.summary.get("exchange", False)
        return reader.table(source, batch.summary["table"], stop_after=stop_after, **options)


def preview_failure(batch, mapping_key, error):
    message = " ".join(error.messages) if isinstance(error, ValidationError) else _("Данные изменились.")
    record_failure(batch, ImportStatus.MAPPED, "mapping_key", str(mapping_key), message)
    return ValidationError(message)


def build_preview(user, batch, mapping_key, *, table=None):
    check_mapping(user, batch, mapping_key)
    try:
        _save_preview(user, batch, table if table is not None else read_preview_table(batch))
    except (IntegrityError, ValidationError) as error:
        raise preview_failure(batch, mapping_key, error) from error


@transaction.atomic
def _save_preview(user, mapped, table):
    batch = for_update(ImportBatch.objects.all()).get(pk=mapped.pk, user=user)
    user = lock_users(user, roles=(Role.DSK,))[user.pk]
    check_mapping(user, batch, mapped.summary["mapping_key"])
    if batch.headers != table.headers:
        raise ValidationError(_("Заголовки изменились. Сопоставьте столбцы заново."))
    extra_summary = {}
    if batch.summary.get("exchange"):
        rows = ExchangePreview(user).rows((number, mapped_row(values, batch.mapping)) for number, values in table.rows)
    else:
        plan = StrategicPlan.objects.filter(pk=batch.summary["plan"]).first()
        period = ReportingPeriod.objects.filter(pk=batch.summary["period"]).first()
        if plan is None or period is None:
            raise ValidationError(_("План или отчётный период больше недоступен."))
        serial_code = serial_column(batch.headers[batch.mapping["code"]])
        source_rows = ((number, mapped_row(values, batch.mapping, serial_code=serial_code))
                       for number, values in table.rows)
        rows = ImportPreview(user, plan, period).rows(source_rows)
        extra_summary["period_revision"] = period.revision
    if not rows and not batch.summary.get("exchange"):
        raise ValidationError(_("Выбранная таблица не содержит строк данных."))
    batch.rows.all().delete()
    for row in rows:
        row.import_batch = batch
    ImportRow.objects.bulk_create(rows)
    batch.status = ImportStatus.PREVIEWED
    batch.summary |= {
        "preview_key": str(uuid4()),
        "row_count": len(rows),
        **extra_summary,
        "unknown_status_rows": [row.row_number for row in rows if row.parsed.get("unknown_status")],
        **Counter(row.action for row in rows),
    }
    batch.save(update_fields=["status", "summary", "updated_at"])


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
