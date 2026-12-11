import re
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Exists, OuterRef, Prefetch, Q
from django.utils.translation import gettext as _

from apps.accounts.models import Department, User
from apps.core.decimals import DECIMAL_PLACES, PORTABLE_DECIMAL_DIGITS
from apps.core.enums import ExecutionStatus, ImportAction, Role, TargetType
from apps.plan.models import Direction, Event, EventAssignee, validate_live_code
from apps.plan.visibility import assignment_types
from apps.reports.models import EventReport
from apps.reports.workflow import ReportWorkflow

from .mapping import FIELDS, looks_like_code, normalized
from .models import ImportRow

STATUSES = {
    "исполнено": ExecutionStatus.DONE, "выполнено": ExecutionStatus.DONE, "+": ExecutionStatus.DONE,
    "частично исполнено": ExecutionStatus.PARTIAL, "частично выполнено": ExecutionStatus.PARTIAL,
    "частично": ExecutionStatus.PARTIAL, "в работе": ExecutionStatus.IN_PROGRESS,
    "в процессе": ExecutionStatus.IN_PROGRESS,
    "не исполнено": ExecutionStatus.NOT_DONE, "неисполнено": ExecutionStatus.NOT_DONE,
    "не выполнено": ExecutionStatus.NOT_DONE, "невыполнено": ExecutionStatus.NOT_DONE,
    "-": ExecutionStatus.NOT_DONE,
} | {status.value: status for status in ExecutionStatus}
STATUS_TRANSLATION = str.maketrans("ё–—−", "е---")
NUMBER_SUFFIXES = ("%", "‰")
BINARY_TARGETS = {"+", "-", "−", "+/-", "+/−"}
AMOUNT = re.compile(r"([+-]?[0-9]+(?:[.,][0-9]+)?)(тыс\.?|млн\.?|млрд\.?)(тг\.?|₸|тенге|kzt)", re.IGNORECASE)
AMOUNT_SCALE = {"тыс": 1_000, "млн": 1_000_000, "млрд": 1_000_000_000}
CURRENCY_UNITS = {"тг", "тг.", "₸", "тенге", "kzt"}
BINARY = {"+": True, "да": True, "1": True, "-": False, "−": False, "нет": False, "0": False}


class RowValues(forms.Form):
    code = forms.CharField(max_length=50)
    title = forms.CharField(max_length=255, required=False)
    unit = forms.CharField(max_length=40, required=False)
    target = forms.DecimalField(max_digits=PORTABLE_DECIMAL_DIGITS, decimal_places=DECIMAL_PLACES, required=False)
    actual = forms.CharField(required=False)
    direction = forms.IntegerField(required=False, min_value=1, max_value=5)
    deadline = forms.DateField(required=False, input_formats=["%d.%m.%Y", "%Y-%m-%d"])
    executors = forms.CharField(required=False)
    status = forms.CharField(required=False)
    comment = forms.CharField(required=False)

    def __init__(self, raw, *, unit=None, existing_code=None):
        self.existing_code = existing_code
        if raw.get("target"):
            unit = unit if unit is not None else raw.get("unit", "")
            raw = raw | {"target": "" if raw["target"] in BINARY_TARGETS else decimal_text(raw, "target", unit)}
        super().__init__(raw)

    def clean_code(self):
        code = self.cleaned_data["code"]
        if code != self.existing_code:
            validate_live_code(code)
        return code


def decimal_text(raw, field, unit):
    value = "".join(raw.get(field, "").split()).replace(",", ".")
    if amount := AMOUNT.fullmatch(value):
        number, scale, _currency = amount.groups()
        return format((Decimal(number) * AMOUNT_SCALE[scale.casefold().rstrip(".")]).normalize(), "f")
    if value.endswith(NUMBER_SUFFIXES) and value[-1] == unit:
        return value[:-1]
    if unit == "%" and field in raw.get("_excel_percent", ()):
        try:
            return format((Decimal(value) * 100).normalize(), "f")
        except (InvalidOperation, ValueError):
            pass
    return value


def import_unit(raw, event):
    inferred = set()
    for field in ("target", "actual"):
        value = raw.get(field, "").rstrip()
        if field in raw.get("_excel_percent", ()):
            inferred.add("%")
        elif value.endswith(NUMBER_SUFFIXES):
            inferred.add(value[-1])
        elif AMOUNT.fullmatch("".join(value.split())):
            inferred.add("тг")
    explicit = raw.get("unit") or ""
    current = (event.unit or "") if event else ""
    unit = explicit or next(iter(sorted(inferred)), "") or current
    if len(inferred) > 1 or (inferred and (explicit or current) and normalized(explicit or current) not in (
        CURRENCY_UNITS if inferred == {"тг"} else inferred
    )):
        return unit, _("Единица измерения не соответствует формату целевого или фактического значения.")
    return unit, None


class ImportPreview:
    def __init__(self, user, plan, period=None):
        self.plan = plan
        self.period = period
        self.directions = Direction.objects.filter(strategic_plan=plan).in_bulk()
        self.by_number = {direction.number: direction for direction in self.directions.values()}
        actuals = EventReport.objects.filter(event_id=OuterRef("pk")).filter(
            Q(actual_value__isnull=False) | Q(actual_binary__isnull=False),
        )
        self.events = Event.objects.visible_to(user).filter(strategic_plan=plan).annotate(
            has_actual=Exists(actuals),
        ).prefetch_related(Prefetch(
            "assignees", queryset=EventAssignee.objects.only("event", "assignable_type", "assignable_id"),
            to_attr="preview_assignments",
        ))
        department_type, user_type = assignment_types()
        self.assignment_types = {"department": department_type.pk, "official": user_type.pk}
        self.names = defaultdict(dict)
        for department in Department.objects.filter(is_active=True):
            for name in {department.name, department.short_name}:
                self.names[normalized(name)][("department", department.pk)] = name
        for official in User.objects.filter(role=Role.OFFICIAL, is_active=True):
            full_name = official.get_full_name()
            names = {full_name, f"{official.last_name} {official.first_name}", f"{official.first_name} {official.last_name}"}
            for name in filter(str.strip, names):
                self.names[normalized(name)][("official", official.pk)] = full_name

    def rows(self, source_rows):
        source_rows = list(source_rows)
        counts = Counter(raw.get("code", "") for _, raw in source_rows)
        codes = [code for code in counts if code]
        events, reports = {}, {}
        for start in range(0, len(codes), 500):
            selected = set(codes[start:start + 500])
            visible = {event.code: event for event in self.events.filter(code__in=selected).order_by("pk")}
            events.update(visible)
            if self.period and visible:
                reports.update({report.event_id: report for report in EventReport.objects.filter(
                    reporting_period=self.period, event_id__in=[event.pk for event in visible.values()],
                )})
        rows = []
        for number, raw in source_rows:
            code = raw.get("code", "")
            event = events.get(code)
            rows.append(self._parse(number, raw, counts[code] > 1, event, reports.get(event.pk) if event else None))
        return rows

    def unmatched_row(self, number, raw, counts):
        return self._parse(number, raw, counts[raw.get("code", "")] > 1, None, None)

    def _parse(self, number, raw, duplicate, event, report):
        unit, unit_error = import_unit(raw, event)
        form = RowValues(raw, unit=unit, existing_code=event.code if event else None)
        form.is_valid()
        errors = [f"{FIELDS[field][0]} · {error}"
                  for field, entries in form.errors.items() for error in entries]
        if unit_error:
            errors.append(unit_error)
        if raw.get("_serial_code") and raw.get("code") and not looks_like_code(raw["code"]):
            errors.append(_("Порядковый номер нельзя использовать как код мероприятия."))
        values = form.cleaned_data
        parsed = self._event_fields(raw, values, event, report, duplicate, errors, unit)
        self._check_report_policy(raw, event, report, parsed, errors)
        action = ImportAction.SKIP if errors else ImportAction.UPDATE if event else ImportAction.CREATE
        return ImportRow(row_number=number, raw=raw, parsed=parsed, errors=errors, action=action)

    def _event_fields(self, raw, values, event, report, duplicate, errors, unit):
        parsed = {"code": raw.get("code", ""), "title": values.get("title") or (event.title if event else "")}
        if parsed["code"] and duplicate:
            errors.append(_("Код повторяется в исходном файле."))

        direction = self.by_number.get(values.get("direction"))
        if not direction and not raw.get("direction") and event:
            direction = self.directions.get(event.direction_id)
        if not direction and not event and not raw.get("direction") and looks_like_code(parsed["code"]):
            prefix = parsed["code"].split(".", 1)[0]
            if len(prefix) < 3:
                direction = self.by_number.get(int(prefix))
        if not direction:
            errors.append(_("Укажите существующий номер направления в выбранном плане."))
        else:
            parsed.update(direction=direction.pk, direction_name=str(direction))
        if not parsed["title"]:
            errors.append(_("Укажите название мероприятия."))
        deadline = values.get("deadline") or (event.deadline if event else None)
        if not deadline:
            errors.append(_("Укажите срок мероприятия."))
        parsed["deadline"] = deadline.isoformat() if deadline else None

        executors = self._executors(values.get("executors", ""), errors)
        if not executors and event is None:
            errors.append(_("Укажите хотя бы одного исполнителя."))
        parsed.update(executors=executors, comment=values.get("comment", ""),
                      status_text=values.get("status", ""), event=event.pk if event else None,
                      event_revision=event.revision if event else None)
        parsed["status"] = STATUSES.get(normalized(parsed["status_text"]).translate(STATUS_TRANSLATION))
        if normalized(parsed["status_text"]) == "не оценено" or (
            report and parsed["status"] and parsed["status"] == report.execution_status
        ):
            parsed["status_text"] = ""
            parsed["status"] = None
        parsed["unknown_status"] = bool(parsed["status_text"] and not parsed["status"])
        self._values(raw, values, event, parsed, errors, unit)
        if event and parsed["target_type"] != event.target_type:
            try:
                event.validate_target_type(previous_type=event.target_type, target_type=parsed["target_type"],
                                           has_actual=event.has_actual)
            except ValidationError as error:
                errors.extend(error.messages)
        return parsed

    def _check_report_policy(self, raw, event, report, parsed, errors):
        if self.period:
            parsed["report_version"] = {"pk": report.pk, "revision": report.revision} if report else "absent"
            if self.period.closed_at:
                errors.append(ReportWorkflow.editability_error(self.period, None))
        if self.period and (raw.get("actual") or parsed["status_text"] or parsed["comment"]):
            report_state = report.state if report else None
            parsed["report_state"] = report_state
            review_only = (
                report_state in ReportWorkflow.reviewed_states and parsed["status"]
                and not raw.get("actual") and not parsed["comment"]
            )
            if review_only:
                parsed["review_only"] = True
                if self._plan_changes(event, parsed):
                    errors.append(_("Строка изменения статуса отчёта не может изменять мероприятие или исполнителей."))
            elif not self.period.closed_at and (error := ReportWorkflow.editability_error(self.period, report_state)):
                errors.append(error)

    def _plan_changes(self, event, parsed):
        target = Decimal(parsed["target"]) if parsed["target"] is not None else None
        if (parsed.get("direction"), parsed["title"], parsed["target_type"], target,
                parsed["unit"], parsed["deadline"]) != (
                event.direction_id, event.title, event.target_type, event.target_value,
                event.unit or "", event.deadline.isoformat()):
            return True
        if parsed["executors"]:
            selected = {(self.assignment_types[row["kind"]], row["id"]) for row in parsed["executors"]}
            return selected != {(item.assignable_type_id, item.assignable_id) for item in event.preview_assignments}
        return False

    def _executors(self, value, errors):
        selected = {}
        for token in filter(None, map(str.strip, re.split(r"[,;]", value))):
            matches = self.names.get(normalized(token), {})
            if len(matches) == 1:
                selected.update(matches)
            elif matches:
                errors.append(_("Несколько исполнителей подходят под «%(name)s».") % {"name": token})
            else:
                errors.append(_("Не найден департамент или должностное лицо «%(name)s».") % {"name": token})
        return [{"kind": kind, "id": pk, "name": name} for (kind, pk), name in selected.items()]

    @staticmethod
    def _values(raw, values, event, parsed, errors, unit):
        target = values.get("target") if raw.get("target") else (event.target_value if event else None)
        if raw.get("target") in BINARY_TARGETS:
            target_type, target = TargetType.BINARY, None
        elif event and not raw.get("target") and unit == (event.unit or ""):
            target_type = event.target_type
        elif target is None:
            target_type = event.target_type if event else TargetType.BINARY
        elif normalized(unit or "") in CURRENCY_UNITS:
            target_type = TargetType.AMOUNT
        elif event and unit == (event.unit or "") and not event.is_binary:
            target_type = event.target_type
        else:
            target_type = TargetType.PERCENT
        actual = values.get("actual")
        parsed.update(unit=unit, target_type=target_type, target=str(target) if target is not None else None, actual=None)
        if not actual:
            return
        if target_type == TargetType.BINARY:
            if normalized(actual) in BINARY:
                parsed["actual"] = BINARY[normalized(actual)]
                return
        else:
            try:
                parsed["actual"] = str(RowValues.base_fields["target"].clean(decimal_text(raw, "actual", unit)))
                return
            except ValidationError:
                pass
        errors.append(_("Укажите корректное фактическое значение."))

