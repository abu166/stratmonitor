from collections import Counter
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy

from apps.audit.models import AuditLog
from apps.core.authz import authorize
from apps.core.enums import AuditAction, ImportAction, ImportSource, ImportStatus, Role
from apps.core.locking import for_update, lock_users
from apps.core.pagination import paginate
from apps.core.private_files import open_private, private_directory, remove_artifact
from apps.core.revisions import RevisionConflict
from apps.plan.models import Event, StrategicPlan
from apps.reports.exchange import COLUMNS
from apps.reports.models import ReportingPeriod

from .exchange import ExchangePreview, exchange_sheet, unavailable_exchange_row
from .forms import SelectTableForm
from .mapping import ImportMapper, serial_column
from .models import ImportBatch, ImportRow
from .permissions import can_import
from .preview import ImportPreview
from .readers import GeneralNumber, PercentageCell, batch_reader, open_reader


def sample_mapping_table(batch, query, *, context, saving):
    selection = query or ({"table": batch.summary["table"], "header_row": batch.summary.get("header_row")}
                          if "table" in batch.summary else None)
    threshold = settings.STRATMONITOR["import_queue_threshold"]
    with batch_reader(batch) as (reader, source):
        context["select"] = select = SelectTableForm(selection, choices=reader.choices(source))
        if not select.is_bound or not select.is_valid():
            return None, None
        index = select.cleaned_data["table"]
        header_row = select.cleaned_data.get("header_row")
        try:
            table = reader.table(source, index, stop_after=threshold + 1 if saving else 25, header_row=header_row)
        except ValidationError:
            table = reader.table(source, index, headers_only=True, header_row=header_row)
            return table, None
    return table, len(table.rows) > threshold if saving else None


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
            status=ImportStatus.UPLOADED,
            headers=list(map(str, COLUMNS.values())) if exchange else [],
            mapping={field: column for column, field in enumerate(COLUMNS)} if exchange else {},
            summary={"mapping_key": str(uuid4())} | (
                {"exchange": True, "table": index, "header_row": 1} if exchange else {}
            ),
        )
    except Exception:
        remove_artifact(relative, relative.parent)
        raise


def application_form(filename, choices):
    stem = Path(filename).stem.casefold().replace("_", " ")
    known_sheets = ("общие сведения", "декомпозиция процесса", "требования к модулю")
    return stem.startswith("форма заявки") or all(
        any(label in str(title).casefold() for _, title in choices) for label in known_sheets
    )


class ImportMappingConflict(RevisionConflict):
    message = gettext_lazy("Сопоставление изменилось. Откройте его заново.")


def lock_mapping(user, batch, mapping_key):
    batch = for_update(ImportBatch.objects.all()).get(pk=batch.pk, user=user)
    user = lock_users(user, roles=(Role.DSK,))[user.pk]
    authorize(user, can_import, batch)
    if batch.status == ImportStatus.COMMITTED or batch.summary.get("mapping_key") != (
        str(mapping_key) if mapping_key is not None else None
    ):
        raise ImportMappingConflict
    return batch


@transaction.atomic
def save_exchange_plan(user, batch, *, plan, mapping_key):
    batch = lock_mapping(user, batch, mapping_key)
    summary = {key: batch.summary[key] for key in ("exchange", "table", "header_row")}
    batch.summary = summary | {"plan": plan.pk, "mapping_key": str(uuid4())}
    batch.status = ImportStatus.MAPPED
    batch.save(update_fields=["status", "summary", "updated_at"])


@transaction.atomic
def save_mapping(user, batch, headers, index, data, mapping, *, queue_preview=None, header_row=None):
    batch = lock_mapping(user, batch, data["mapping_key"])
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
    if (batch.status != ImportStatus.MAPPED or batch.summary.get("mapping_key") != str(mapping_key)
            or not batch.summary.get("plan")):
        raise ImportMappingConflict


@transaction.atomic
def reset_preview(user, batch, mapping_key, preview_key):
    from .jobs import ACTIVE, import_job

    batch = lock_mapping(user, batch, mapping_key)
    job = import_job(batch)
    if (batch.status != ImportStatus.PREVIEWED or batch.summary.get("preview_key") != str(preview_key)
            or (job and job.status in ACTIVE)):
        raise ImportMappingConflict
    batch.summary = {key: batch.summary[key] for key in (
        "plan", "period", "exchange", "table", "header_row", "queue_preview",
    ) if key in batch.summary}
    batch.summary["mapping_key"] = str(uuid4())
    batch.status = ImportStatus.MAPPED
    batch.save(update_fields=["status", "summary", "updated_at"])
    return batch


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
    plan = StrategicPlan.objects.filter(pk=batch.summary.get("plan")).first()
    if plan is None:
        message = (_("Стратегический план больше недоступен.") if batch.summary.get("exchange")
                   else _("План или отчётный период больше недоступен."))
        raise ValidationError(message)
    if batch.summary.get("exchange"):
        rows = ExchangePreview(user, plan.pk).rows(
            (number, mapped_row(values, batch.mapping)) for number, values in table.rows
        )
    else:
        period = ReportingPeriod.objects.filter(pk=batch.summary["period"]).first()
        if period is None:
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
        **preview_counts(rows, exchange=batch.summary.get("exchange", False)),
        "error_count": sum(bool(row.errors) or bool(row.parsed.get("unknown_status")) for row in rows),
        **extra_summary,
        "unknown_status_rows": [row.row_number for row in rows if row.parsed.get("unknown_status")],
        **Counter(row.action for row in rows),
    }
    batch.save(update_fields=["status", "summary", "updated_at"])


def preview_counts(rows, *, exchange):
    applies = [row for row in rows if row.action != ImportAction.SKIP]
    without_statuses = sum(not row.parsed.get("review_only") and (
        not exchange or any(row.parsed.get(field) for field in ("event_changes", "edits_values", "edits_deadline"))
    ) for row in applies)
    return {"row_count": len(rows), "with_statuses": len(applies), "without_statuses": without_statuses}


def import_counts(batch):
    counts = batch.summary
    if batch.status == ImportStatus.COMMITTED:
        applied = counts.get("applied_rows")
        if applied is None:
            applied = AuditLog.objects.filter(
                action=AuditAction.IMPORT, subject_type="importbatch", subject_id=str(batch.pk),
            ).order_by("-pk").values_list("changes__rows", flat=True).first()
        total = counts.get("row_count")
        if total is None:
            total = batch.rows.count()
        return {"applied": applied, "skipped": None if applied is None else total - applied}

    if not {"row_count", "with_statuses", "without_statuses"} <= counts.keys():
        counts = preview_counts(list(batch.rows.only("action", "parsed")), exchange=counts.get("exchange", False))
    return {
        "with_statuses": counts["with_statuses"], "without_statuses": counts["without_statuses"],
        "skip_with": counts["row_count"] - counts["with_statuses"],
        "skip_without": counts["row_count"] - counts["without_statuses"],
    }


def preview_page(request, batch, *, errors_only=False):
    rows = batch.rows.all()
    if errors_only:
        rows = rows.filter(~Q(errors=[]) | Q(parsed__unknown_status=True))
    page = paginate(request, rows)
    rows = list(page)
    visible = Event.objects.visible_to(request.user)
    source_ids = {row.parsed["event"] for row in rows if row.parsed.get("event")}
    hidden_ids = source_ids.difference(visible.filter(pk__in=source_ids).values_list("pk", flat=True))
    hidden = [row for row in rows if row.parsed.get("event") in hidden_ids]
    exchange = batch.summary.get("exchange")
    if not exchange:
        # Older previews stored unavailable rows without an event key.
        hidden.extend(row for row in rows if "event" not in row.parsed)
    if hidden and exchange:
        replacements = {row.row_number: unavailable_exchange_row(row.row_number, row.raw) for row in hidden}
    elif hidden:
        plan = StrategicPlan.objects.filter(pk=batch.summary.get("plan")).first()
        period = ReportingPeriod.objects.filter(pk=batch.summary.get("period")).first()
        preview = ImportPreview(request.user, plan, period)
        codes = {row.raw.get("code", "") for row in hidden}
        counts = Counter(batch.rows.filter(raw__code__in=codes).values_list("raw__code", flat=True))
        replacements = {row.row_number: preview.unmatched_row(row.row_number, row.raw, counts) for row in hidden}
    if hidden:
        page.object_list = [replacements.get(row.row_number, row) for row in rows]
        page.preview_changed = True
    if exchange:
        periods = ReportingPeriod.objects.in_bulk({row.parsed["period"] for row in page if row.parsed.get("period")})
        for row in page:
            row.display_period = periods.get(row.parsed.get("period"))
    return page
