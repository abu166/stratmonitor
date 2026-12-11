import re
from collections import Counter, defaultdict
from itertools import batched

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Exists, OuterRef, Q
from django.utils.translation import gettext as _

from apps.core.enums import ExecutionStatus, ImportAction, TargetType
from apps.core.office_text import excel_text
from apps.plan.models import Direction, Event
from apps.reports.deadlines import DeadlineResolver
from apps.reports.exchange import COLUMNS, SHEET_NAME, period_key
from apps.reports.models import EventReport, ReportingPeriod
from apps.reports.workflow import ReportWorkflow

from .mapping import normalized
from .models import ImportRow
from .preview import BINARY, RowValues, STATUS_TRANSLATION, STATUSES, decimal_text, import_unit


def exchange_sheet(reader, book):
    from .readers import SpreadsheetTableReader

    if reader is SpreadsheetTableReader and SHEET_NAME in book.sheetnames:
        index = book.sheetnames.index(SHEET_NAME)
        table = reader.table(book, index, header_row=1, headers_only=True, exchange=True)
        if table.headers == list(map(str, COLUMNS.values())):
            return index
    return None


class ExchangeValues(forms.Form):
    plan = forms.IntegerField(min_value=1, max_value=2**63 - 1)
    code = forms.CharField(max_length=50, strip=False)
    period = forms.RegexField(r"\A[0-9]{4}-II?\Z", max_length=7)
    direction = RowValues.base_fields["direction"]
    target_type = forms.CharField()
    target = RowValues.base_fields["target"]
    actual = RowValues.base_fields["actual"]
    unit = RowValues.base_fields["unit"]
    deadline = forms.DateField(input_formats=["%d.%m.%Y", "%Y-%m-%d"])
    report_deadline = forms.DateField(input_formats=["%d.%m.%Y", "%Y-%m-%d"])
    comment = forms.CharField(required=False, strip=False)
    status_comment = forms.CharField(required=False, strip=False)
    status = RowValues.base_fields["status"]


def row_key(raw):
    plan = raw["plan"].strip()
    period = raw["period"].strip()
    return (
        int(plan) if re.fullmatch(r"[0-9]{1,19}", plan) and int(plan) < 2**63 else None,
        raw["code"],
        period,
    )


def unavailable_exchange_row(number, raw):
    return ImportRow(
        row_number=number, raw=raw, parsed={"code": raw["code"], "period_key": raw["period"]},
        errors=[_("Отчёт с таким планом, кодом и периодом недоступен.")], action=ImportAction.SKIP,
    )


class ExchangePreview:
    def __init__(self, user, plan_id):
        self.user = user
        self.plan_id = plan_id

    def rows(self, source_rows):
        rows = list(source_rows)
        keys = Counter(row_key(raw) for _, raw in rows)
        years = {int(period[:4]) for plan, _, period in keys
                 if plan == self.plan_id and re.fullmatch(r"[0-9]{4}-II?", period)}
        periods = {period_key(period): period for period in ReportingPeriod.objects.filter(year__in=years)}
        directions = {(item.strategic_plan_id, item.number): item
                      for item in Direction.objects.filter(strategic_plan_id=self.plan_id)}
        report_actuals = EventReport.objects.filter(event_id=OuterRef("pk")).filter(
            Q(actual_value__isnull=False) | Q(actual_binary__isnull=False),
        )
        events = {}
        codes = {code for plan, code, _period in keys if plan == self.plan_id and code}
        for chunk in batched(codes, 200, strict=False):
            events.update({
                (item.strategic_plan_id, item.code): item for item in Event.objects.visible_to(self.user)
                .filter(strategic_plan_id=self.plan_id, code__in=chunk).annotate(has_actual=Exists(report_actuals))
            })
        reports = {}
        report_keys = {
            (events[plan, code].pk, periods[key].pk)
            for plan, code, key in keys if (plan, code) in events and key in periods
        }
        for chunk in batched(report_keys, 200, strict=False):
            scope = Q(*[Q(event_id=event_id, reporting_period_id=period_id)
                        for event_id, period_id in chunk], _connector=Q.OR)
            reports.update({
                (report.event_id, report.reporting_period_id): report for report in EventReport.objects.filter(scope)
            })
        result = []
        plan_changes = defaultdict(dict)
        conflicts = set()
        for number, raw in rows:
            plan, code, key = row_key(raw)
            if plan != self.plan_id:
                result.append(ImportRow(
                    row_number=number, raw=raw, parsed={"code": code, "period_key": key},
                    errors=[_("Идентификатор плана в строке не совпадает с выбранным планом.")],
                    action=ImportAction.SKIP,
                ))
                continue
            event, period = events.get((plan, code)), periods.get(key)
            report = reports.get((event.pk, period.pk)) if event and period else None
            row = self._parse(number, raw, keys[plan, code, key] > 1, event, period, report, directions)
            result.append(row)
            if row.action == ImportAction.UPDATE:
                changes = plan_changes[event.pk]
                if row.parsed["edits_values"] and changes.setdefault("target_type", row.parsed["target_type"]) != (
                    row.parsed["target_type"]
                ):
                    conflicts.add(event.pk)
                for field, value in row.parsed["event_changes"].items():
                    if changes.setdefault(field, value) != value:
                        conflicts.add(event.pk)
        for row in result:
            if row.parsed.get("event") in conflicts:
                row.errors.append(_("Для одного мероприятия указаны разные изменения в разных периодах."))
                row.action = ImportAction.SKIP
        return result

    @staticmethod
    def _parse(number, raw, duplicate, event, period, report, directions):
        unit, unit_error = import_unit(raw, None)
        form = ExchangeValues(raw | {"target": decimal_text(raw, "target", unit), "unit": unit})
        form.is_valid()
        errors = [f"{COLUMNS[field]} · {error}" for field, entries in form.errors.items() for error in entries]
        values = form.cleaned_data
        parsed = {"code": raw["code"], "period_key": raw["period"]}
        row = ImportRow(row_number=number, raw=raw, parsed=parsed, errors=errors, action=ImportAction.SKIP)
        if duplicate:
            errors.append(_("Строка с этим планом, кодом и периодом повторяется."))
        if not report:
            errors.append(_("Отчёт с таким планом, кодом и периодом недоступен."))
        if unit_error:
            errors.append(unit_error)
        if errors:
            return row

        types = {normalized(str(item.label)): item for item in TargetType} | {item.value: item for item in TargetType}
        target_type = types.get(normalized(values["target_type"]))
        direction = directions.get((event.strategic_plan_id, values["direction"]))
        if not direction:
            errors.append(_("Укажите существующий номер направления в выбранном плане."))
        if not target_type:
            errors.append(_("Укажите допустимый тип цели."))
        target = values["target"]
        if target_type == TargetType.BINARY and target is not None:
            errors.append(_("Для цели «Выполнено / не выполнено» оставьте значение пустым."))
        try:
            event.validate_target_type(previous_type=event.target_type, target_type=target_type, has_actual=event.has_actual)
        except ValidationError as error:
            errors.extend(error.messages)
        actual = None
        if values["actual"]:
            if target_type == TargetType.BINARY:
                actual = BINARY.get(normalized(values["actual"]))
                if actual is None:
                    errors.append(_("Укажите «Да» или «Нет» для фактического выполнения."))
            else:
                try:
                    actual = RowValues.base_fields["target"].clean(decimal_text(raw, "actual", unit))
                except ValidationError as error:
                    errors.extend(error.messages)

        status_text = normalized(values["status"]).translate(STATUS_TRANSLATION)
        status = STATUSES.get(status_text)
        if status_text not in ("", "не оценено") and status is None:
            errors.append(_("Укажите допустимый статус исполнения."))
        if errors:
            return row
        return ExchangePreview._compare(row, event, period, report, direction, values, target_type, target, actual, status)

    @staticmethod
    def _compare(row, event, period, report, direction, values, target_type, target, actual, status):
        unit = values["unit"]
        # Excel limits cell text. An unchanged projection must preserve the full database comment.
        for field, original in (("comment", report.executor_comment), ("status_comment", report.status_comment)):
            if values[field] == excel_text(original)[0]:
                values[field] = original
        event_values = {
            "direction_id": direction.pk, "target_type": target_type, "target_value": target,
            "unit": unit or None, "deadline": values["deadline"],
        }
        event_changes = {field: serialized(value) for field, value in event_values.items()
                         if value != getattr(event, field) and not (field == "unit" and not event.unit and not value)}
        original_actual = report.actual_binary if event.is_binary else report.actual_value
        edits_values = actual != original_actual or values["comment"] != report.executor_comment
        edits_deadline = values["report_deadline"] != DeadlineResolver.effective_deadline(period, report)
        edits_status = bool(status and status != report.execution_status)
        edits_status_comment = bool(status and values["status_comment"] != report.status_comment)
        if not status and values["status_comment"] != report.status_comment:
            row.errors.append(_("Для изменения комментария ДСК укажите статус исполнения."))
        if (edits_status or edits_status_comment) and status in {ExecutionStatus.PARTIAL, ExecutionStatus.NOT_DONE} and (
            not values["status_comment"].strip()
        ):
            row.errors.append(_("Для выбранного статуса укажите комментарий ДСК."))
        if edits_values and (error := ReportWorkflow.editability_error(period, report.state)):
            row.errors.append(error)
        if edits_deadline and values["report_deadline"] < period.submission_opens_on:
            row.errors.append(_("Срок должен быть не раньше начала приёма."))
        if edits_status and report.state not in ReportWorkflow.reviewed_states and period.closed_at:
            row.errors.append(_("Отчётный период закрыт."))
        row.parsed.update(
            title=event.title, direction_name=str(direction), target_type=target_type,
            target=serialized(target), actual=serialized(actual),
            unit=unit, deadline=values["deadline"].isoformat(), report_deadline=values["report_deadline"].isoformat(),
            comment=values["comment"], status=status, status_text=values["status"], status_comment=values["status_comment"],
            event=event.pk, event_revision=event.revision, period=period.pk, period_revision=period.revision,
            report=report.pk, report_revision=report.revision, event_changes=event_changes,
            edits_values=edits_values, edits_deadline=edits_deadline, edits_status=edits_status,
            edits_status_comment=edits_status_comment, unchanged=not any(
                (event_changes, edits_values, edits_deadline, edits_status, edits_status_comment, row.errors)
            ),
        )
        if not row.errors and not row.parsed["unchanged"]:
            row.action = ImportAction.UPDATE
        return row


def serialized(value):
    if value is None or isinstance(value, (int, str)):
        return value
    return value.isoformat() if hasattr(value, "isoformat") else str(value)
