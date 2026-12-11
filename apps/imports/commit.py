from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext as _, gettext_lazy

from apps.accounts.models import Department, User
from apps.audit.services import AuditLogger, snapshot
from apps.core.authz import authorize
from apps.core.enums import AuditAction, ImportAction, ImportStatus, ReportState, Role, TargetType
from apps.core.locking import for_update, lock_rows, lock_users
from apps.core.revisions import RevisionConflict
from apps.plan.forms import EventForm
from apps.plan.models import Direction, Event, EventAssignee, StrategicPlan
from apps.plan.services import notify_deadline, persist_event, save_assignments
from apps.plan.visibility import assignment_types
from apps.reports.models import EventReport, ReportingPeriod
from apps.reports.workflow import ReportWorkflow

from .exchange import ExchangePreview, row_key
from .models import ImportBatch
from .permissions import can_import
from .preview import ImportPreview


class ImportPreviewConflict(RevisionConflict):
    message = gettext_lazy("Данные изменились после предпросмотра. Сформируйте предпросмотр заново.")


def check_preview_key(batch, preview_key, *, conflict):
    if batch.status != ImportStatus.PREVIEWED or batch.summary.get("preview_key") != str(preview_key):
        raise conflict


class ImportCommitter:
    def __init__(self, request):
        self.request = request
        self.user = request.user
        self.workflow = ReportWorkflow(self.user, request=request)

    @transaction.atomic
    def commit(self, batch, *, apply_statuses, preview_key):
        batch = for_update(ImportBatch.objects.all()).get(pk=batch.pk, user=self.user)
        authorize(self.user, can_import, batch)
        check_preview_key(batch, preview_key, conflict=ValidationError(_("Предпросмотр изменился. Откройте его заново.")))
        rows = list(batch.rows.exclude(action=ImportAction.SKIP))
        if batch.summary.get("exchange"):
            return self._commit_exchange(batch, rows, apply_statuses)
        plan_id, period_id = batch.summary["plan"], batch.summary["period"]
        direction_ids = {row.parsed["direction"] for row in rows}
        events = Event.objects.visible_to(self.user).filter(
            strategic_plan_id=plan_id, code__in={row.parsed["code"] for row in rows},
        )
        locked = lock_rows(
            StrategicPlan.objects.filter(pk=plan_id),
            Direction.objects.filter(Q(pk__in=direction_ids) | Q(strategic_plan_id=plan_id)),
            ReportingPeriod.objects.filter(pk=period_id),
            events,
            EventReport.objects.filter(event_id__in=events.values("pk"), reporting_period_id=period_id),
        )
        self._lock_actor_and_assignees(rows, locked[Event])
        plan = locked[StrategicPlan].get(plan_id)
        period = locked[ReportingPeriod].get(period_id)
        directions = locked[Direction]
        if (plan is None or period is None or period.closed_at
                or period.revision != batch.summary.get("period_revision")
                or any(pk not in directions or directions[pk].strategic_plan_id != plan_id for pk in direction_ids)):
            raise ImportPreviewConflict
        if not rows:
            raise ValidationError(_("Нет строк для применения."))

        current = ImportPreview(self.user, plan, period).rows((row.row_number, row.raw) for row in rows)
        if any(old.action != new.action or old.parsed != new.parsed for old, new in zip(rows, current, strict=True)):
            raise ImportPreviewConflict
        applicable = [row for row in current if apply_statuses or not row.parsed.get("review_only")]
        if not applicable:
            raise ValidationError(_("Для обновления статусов отчётов отметьте «Применить статусы из файла»."))
        for row in applicable:
            self._apply(row.parsed, period, apply_statuses)
        record_applied_rows(batch, len(applicable))
        AuditLogger.record(AuditAction.IMPORT, batch, request=self.request,
                           changes={"plan": plan.pk, "period": period.pk, "rows": len(applicable),
                                    "apply_statuses": apply_statuses})

    def _commit_exchange(self, batch, rows, apply_statuses):
        plan_id = batch.summary.get("plan")
        if not plan_id or any(row_key(row.raw)[0] != plan_id for row in rows):
            raise ImportPreviewConflict
        if not rows and batch.rows.exclude(parsed__unchanged=True).exists():
            raise ValidationError(_("Нет строк для применения."))
        event_ids = {row.parsed["event"] for row in rows}
        events = Event.objects.visible_to(self.user).filter(pk__in=event_ids, strategic_plan_id=plan_id)
        locked = lock_rows(
            StrategicPlan.objects.filter(pk=plan_id),
            Direction.objects.filter(strategic_plan_id=plan_id),
            ReportingPeriod.objects.filter(pk__in={row.parsed["period"] for row in rows}),
            events,
            EventReport.objects.filter(pk__in={row.parsed["report"] for row in rows}, event_id__in=events.values("pk")),
        )
        self.user = lock_users(self.user, roles=(Role.DSK,))[self.user.pk]
        authorize(self.user, can_import, batch)
        self.workflow.actor = self.user
        if plan_id not in locked[StrategicPlan] or locked[Event].keys() != event_ids:
            raise ImportPreviewConflict
        current = ExchangePreview(self.user, plan_id).rows((row.row_number, row.raw) for row in rows)
        if any(new.action != ImportAction.UPDATE or old.parsed != new.parsed
               for old, new in zip(rows, current, strict=True)):
            raise ImportPreviewConflict

        changes_by_event = {}
        for row in current:
            values = row.parsed
            changes_by_event.setdefault(values["event"], {}).update(values["event_changes"])
        for event_id, changes in changes_by_event.items():
            if changes:
                self._apply_exchange_event(locked[Event][event_id], changes)
        applied = sum(self._apply_exchange_report(row.parsed, locked, apply_statuses) for row in current)
        if rows and not applied:
            raise ValidationError(_("Для обновления статусов отчётов отметьте «Применить статусы из файла»."))
        record_applied_rows(batch, applied)
        AuditLogger.record(AuditAction.IMPORT, batch, request=self.request,
                           changes={"plan": plan_id, "rows": applied, "apply_statuses": apply_statuses})

    def _apply_exchange_event(self, event, changes):
        before = snapshot(event, EventForm.Meta.fields)
        for field, value in changes.items():
            if field == "target_value" and value is not None:
                value = Decimal(value)
            elif field == "deadline":
                value = date.fromisoformat(value)
            setattr(event, field, value)
        if persist_event(self.request, event, before, fields=tuple(changes)):
            notify_deadline(event)

    def _apply_exchange_report(self, values, locked, apply_statuses):
        report = locked[EventReport][values["report"]]
        period = locked[ReportingPeriod][values["period"]]
        edited = bool(values["event_changes"] or values["edits_values"] or values["edits_deadline"])
        if values["edits_values"]:
            actual = values["actual"]
            self.workflow.save_draft(
                report, actual_binary=actual if isinstance(actual, bool) else None,
                actual_value=Decimal(actual) if actual is not None and not isinstance(actual, bool) else None,
                executor_comment=values["comment"],
            )
        if values["edits_deadline"]:
            deadline = date.fromisoformat(values["report_deadline"])
            self.workflow.change_deadline(report, None if deadline == period.submission_deadline else deadline)
        if apply_statuses and values["edits_status"]:
            self.workflow.set_status(
                report, values["status"], comment=values["status_comment"], reason=_("Импорт"),
                importing=report.state not in ReportWorkflow.reviewed_states,
            )
            return True
        if apply_statuses and values["edits_status_comment"]:
            self.workflow.edit_status_comment(report, values["status_comment"])
            return True
        return edited

    def _lock_actor_and_assignees(self, rows, events):
        executors = [executor for row in rows for executor in row.parsed["executors"]]
        departments = {executor["id"] for executor in executors if executor["kind"] == "department"}
        officials = {executor["id"] for executor in executors if executor["kind"] == "official"}
        responsible = EventAssignee.objects.filter(
            event_id__in=events, assignable_id__in=departments, responsible_user__isnull=False,
        ).values_list("responsible_user_id", flat=True)
        self.user = lock_users(self.user, *(officials | set(responsible)), roles=(Role.DSK,))[self.user.pk]
        self.workflow.actor = self.user
        list(for_update(Department.objects.filter(pk__in=departments)))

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
        changed_deadline = persist_event(
            self.request, event, before, fields=("direction", "code", "title", "unit", "target_type", "target_value", "deadline"),
        )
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
                raise ImportPreviewConflict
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


def record_applied_rows(batch, applied):
    batch.status = ImportStatus.COMMITTED
    batch.summary["applied_rows"] = applied
    total = batch.summary.get("row_count")
    batch.summary["skipped_rows"] = (batch.rows.count() if total is None else total) - applied
    batch.save(update_fields=["status", "summary", "updated_at"])
