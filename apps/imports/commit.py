from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from apps.accounts.models import Department, User
from apps.audit.services import AuditLogger, snapshot
from apps.core.authz import authorize
from apps.core.enums import AuditAction, ImportAction, ImportStatus, ReportState, TargetType
from apps.plan.forms import EventForm
from apps.plan.models import Event, StrategicPlan
from apps.plan.services import notify_deadline, persist_event, save_assignments
from apps.plan.visibility import assignment_types
from apps.reports.models import ReportingPeriod
from apps.reports.workflow import ReportWorkflow

from .models import ImportBatch
from .permissions import can_import
from .preview import ImportPreview


class ImportCommitter:
    def __init__(self, request):
        self.request = request
        self.user = request.user
        self.workflow = ReportWorkflow(self.user, request=request)

    @transaction.atomic
    def commit(self, batch, *, apply_statuses, preview_key):
        batch = ImportBatch.objects.select_for_update().get(pk=batch.pk, user=self.user)
        authorize(self.user, can_import, batch)
        if batch.status != ImportStatus.PREVIEWED or batch.summary.get("preview_key") != str(preview_key):
            raise ValidationError(_("Предпросмотр изменился. Откройте его заново."))
        plan = StrategicPlan.objects.select_for_update().filter(pk=batch.summary["plan"]).first()
        period = ReportingPeriod.objects.filter(pk=batch.summary["period"]).first()
        if plan is None or period is None:
            raise ValidationError(_("План или отчётный период больше недоступен."))

        preview = ImportPreview(self.user, plan, period, lock=True)
        rows = list(batch.rows.exclude(action=ImportAction.SKIP))
        if not rows:
            raise ValidationError(_("Нет строк для применения."))
        current = preview.rows((row.row_number, row.raw) for row in rows)
        if any(old.action != new.action or old.parsed != new.parsed for old, new in zip(rows, current, strict=True)):
            raise ValidationError(_("Данные изменились. Сформируйте предпросмотр заново."))
        applicable = [row for row in current if apply_statuses or not row.parsed.get("review_only")]
        if not applicable:
            raise ValidationError(_("Для обновления статусов отчётов отметьте «Применить статусы из файла»."))
        for row in applicable:
            self._apply(row.parsed, period, apply_statuses)
        batch.status = ImportStatus.COMMITTED
        batch.save(update_fields=["status", "updated_at"])
        AuditLogger.record(AuditAction.IMPORT, batch, request=self.request,
                           changes={"plan": plan.pk, "period": period.pk, "rows": len(applicable),
                                    "apply_statuses": apply_statuses})

    def _apply(self, values, period, apply_statuses):
        event_id = values["event"]
        event = (Event.objects.visible_to(self.user).get(pk=event_id) if event_id
                 else Event(target_year=period.year))
        if values.get("review_only"):
            report = event.reports.get(reporting_period=period)
            if report.execution_status != values["status"] or report.state != ReportState.ACCEPTED:
                self.workflow.set_status(
                    report, values["status"], comment=_("Импорт"),
                    reason=_("Импорт") if report.execution_status and report.execution_status != values["status"] else "",
                )
            return

        before = snapshot(event, EventForm.Meta.fields) if event_id else {}
        event.direction_id = values["direction"]
        event.code, event.title = values["code"], values["title"]
        event.unit = values["unit"] or None
        event.target_type = values["target_type"]
        event.target_value = Decimal(values["target"]) if values["target"] is not None else None
        event.deadline = date.fromisoformat(values["deadline"])
        changed_deadline = persist_event(self.request, event, before)
        if values["executors"]:
            self._assign(event, values["executors"])
        if changed_deadline:
            notify_deadline(event)

        if values["actual"] is not None or values["status_text"] or (
            values.get("report_state") and values["comment"]
        ):
            report = self.workflow.get_or_create(event, period)
            actual = values["actual"]
            if event.target_type != TargetType.BINARY and actual is not None:
                actual = Decimal(actual)
            self.workflow.import_values(
                report, actual=actual, comment=values["comment"],
                status=values["status"] if apply_statuses else None, status_text=values["status_text"],
            )

    def _assign(self, event, executors):
        department_type, user_type = assignment_types()
        previous = {(row.assignable_type_id, row.assignable_id): row
                    for row in event.assignees.select_related("responsible_user")}
        departments = Department.objects.in_bulk(row["id"] for row in executors if row["kind"] == "department")
        officials = User.objects.in_bulk(row["id"] for row in executors if row["kind"] == "official")
        assignments = []
        for executor in executors:
            pk = executor["id"]
            department = executor["kind"] == "department"
            target = departments.get(pk) if department else officials.get(pk)
            if target is None:
                raise ValidationError(_("Исполнитель больше недоступен. Сформируйте предпросмотр заново."))
            old = previous.get(((department_type if department else user_type).pk, pk))
            responsible = old.responsible_user if old else None
            assignments.append({
                "department": target if department else None,
                "official": None if department else target,
                "responsible_user": responsible,
                "is_lead": bool(old and old.is_lead),
            })
        if not any(row["is_lead"] for row in assignments):
            assignments[0]["is_lead"] = True
        save_assignments(self.request, event, assignments)
