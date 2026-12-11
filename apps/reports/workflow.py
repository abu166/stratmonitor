from functools import partial

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.audit.services import AuditLogger, changes_between, snapshot
from apps.chat.models import EventMessage
from apps.core.authz import authorize
from apps.core.decimals import validate_portable_decimal
from apps.core.enums import AuditAction, ExecutionStatus, ReportState, Role
from apps.core.locking import lock_event_actor, lock_rows
from apps.notifications.services import notify
from apps.plan.models import Event
from apps.plan.recipients import executor_users

from .deadlines import DeadlineResolver
from .models import EventReport, ReportingPeriod, ReportStatusHistory
from .obligations import OUTSTANDING_STATES
from .permissions import can_set_status, is_report_editor


class WorkflowError(ValidationError):
    pass


class ReportEditabilityError(WorkflowError):
    pass


def _lock_report_scope(event_id, period_id):
    """Lock unscoped rows for a caller inside a transaction.

    HTTP callers scope request IDs through visible_to and recheck actor and
    action permissions under the locks. Scheduled reminders pass IDs selected
    by the obligations service and recheck the obligation under the locks.
    """
    rows = lock_rows(
        ReportingPeriod.objects.filter(pk=period_id),
        Event.objects.filter(pk=event_id),
        EventReport.objects.filter(event_id=event_id, reporting_period_id=period_id),
    )
    event = rows[Event].get(event_id)
    period = rows[ReportingPeriod].get(period_id)
    if event is None:
        raise Event.DoesNotExist
    if period is None:
        raise ReportingPeriod.DoesNotExist
    report = next(iter(rows[EventReport].values()), None)
    if report:
        report.event, report.reporting_period = event, period
    return event, period, report


def lock_report(report):
    _, _, locked = _lock_report_scope(report.event_id, report.reporting_period_id)
    if locked is None or locked.pk != report.pk:
        raise EventReport.DoesNotExist
    return locked


class ReportWorkflow:
    reviewed_states = frozenset({ReportState.SUBMITTED, ReportState.ACCEPTED})

    def __init__(self, actor, *, request=None, now=timezone.now, mail=True, timestamp_ceiling=None):
        self.actor = actor
        self.request = request
        self.now = now
        self.mail = mail
        self.timestamp_ceiling = timestamp_ceiling

    @transaction.atomic
    def get_or_create(self, event, period):
        event, period, report = _lock_report_scope(event.pk, period.pk)
        self.authorize_edit(event)
        return report or self.ensure_report(event, period)

    def ensure_report(self, event, period):
        """Get the report while the caller holds the event and period locks."""
        report, created = EventReport.objects.get_or_create(event=event, reporting_period=period)
        if created:
            self._audit(AuditAction.CREATE, report, {"state": report.state})
        return report

    @transaction.atomic
    def save_draft(self, report, *, actual_value=None, actual_binary=None, executor_comment=""):
        report = lock_report(report)
        self._require_editable(report)
        self._save_values(report, actual_value, actual_binary, executor_comment)
        return report

    @transaction.atomic
    def submit(self, report):
        report = lock_report(report)
        self._require_editable(report)
        now = self.now()
        if not DeadlineResolver.submissions_open(report.reporting_period, DeadlineResolver.local_date(now)):
            raise WorkflowError(_("Приём отчётов за этот период ещё не начался."))
        deadline = DeadlineResolver.effective_deadline(report.reporting_period, report)
        submitted_at = self._timestamp(now)
        late = DeadlineResolver.local_date(submitted_at) > deadline
        self._transition(report, ReportState.SUBMITTED, AuditAction.REPORT_SUBMITTED,
                         submitted_at=submitted_at, submitted_by=self.actor, submitted_late=late,
                         submitted_deadline=deadline)
        self._announce(report, "ReportSubmitted", _("Отчёт отправлен на проверку."),
                       User.objects.filter(role=Role.DSK))
        return report

    @transaction.atomic
    def return_for_rework(self, report, comment):
        report = lock_report(report)
        self.authorize_review(report)
        if report.state != ReportState.SUBMITTED:
            raise WorkflowError(_("Вернуть на доработку можно только отчёт на проверке."))
        comment = comment.strip()
        if not comment:
            raise WorkflowError(_("Укажите комментарий для доработки."))
        self._transition(report, ReportState.RETURNED, AuditAction.REPORT_RETURNED,
                         returned_at=self._timestamp(), return_comment=comment)
        self._announce(report, "ReportReturned", _("Отчёт возвращён на доработку."), executor_users(report.event))
        return report

    def assign_status(self, report, status, *, comment="", reason=""):
        return self.set_status(report, status, comment=comment, reason=reason)

    @transaction.atomic
    def set_status(self, report, status, *, comment="", reason="", importing=False):
        report = lock_report(report)
        self.authorize_review(report)
        if importing:
            self._require_editable(report)
        elif report.state not in self.reviewed_states:
            raise WorkflowError(_("Статус можно присвоить отчёту на проверке или принятому отчёту."))
        return self._set_status(report, status, comment=comment, reason=reason)

    @transaction.atomic
    def import_values(self, report, *, actual=None, comment="", status=None, status_text=""):
        report = lock_report(report)
        self.authorize_review(report)
        self._require_editable(report)
        executor_comment = comment or report.executor_comment
        if status_text and not status:
            status_line = _("Статус из файла: %(status)s") % {"status": status_text}
            if status_line not in executor_comment.splitlines():
                executor_comment = "\n".join(filter(None, (executor_comment, status_line)))
        actual_value = actual if actual is not None and not report.event.is_binary else report.actual_value
        actual_binary = actual if actual is not None and report.event.is_binary else report.actual_binary
        self._save_values(report, actual_value, actual_binary, executor_comment)
        if status:
            return self.set_status(report, status, comment=_("Импорт"),
                                   reason=_("Импорт") if report.execution_status else "", importing=True)
        return report

    @transaction.atomic
    def edit_status_comment(self, report, comment):
        report = lock_report(report)
        self.authorize_review(report)
        if not report.execution_status:
            raise WorkflowError(_("Сначала присвойте статус исполнения."))
        if report.execution_status in {ExecutionStatus.PARTIAL, ExecutionStatus.NOT_DONE} and not comment.strip():
            raise WorkflowError(_("Для выбранного статуса укажите комментарий."))
        changes = changes_between({"status_comment": report.status_comment}, {"status_comment": comment})
        if changes:
            self._save(report, status_comment=comment)
            self._audit(AuditAction.UPDATE, report, changes)

    def _save_values(self, report, actual_value, actual_binary, executor_comment):
        if not report.event.is_binary and actual_value is not None and actual_value != report.actual_value:
            actual_value = EventReport._meta.get_field("actual_value").to_python(actual_value)
            validate_portable_decimal(actual_value)
        values = {
            "actual_value": None if report.event.is_binary else actual_value,
            "actual_binary": actual_binary if report.event.is_binary else None,
            "executor_comment": executor_comment,
        }
        changes = changes_between(snapshot(report, values), values)
        self._save(report, **values)
        self._audit(AuditAction.REPORT_SAVED, report, changes)

    def _set_status(self, report, status, *, comment, reason):
        if status not in ExecutionStatus.values:
            raise WorkflowError(_("Выберите статус исполнения."))
        comment, reason = comment.strip(), reason.strip()
        previous = report.execution_status
        if status in {ExecutionStatus.PARTIAL, ExecutionStatus.NOT_DONE} and not comment:
            raise WorkflowError(_("Для выбранного статуса укажите комментарий."))
        if previous and previous != status and not reason:
            raise WorkflowError(_("Укажите причину изменения статуса."), code="status_reason")
        if report.state == ReportState.ACCEPTED and previous == status:
            raise WorkflowError(_("Этот статус уже присвоен."))
        ReportStatusHistory.objects.create(
            event_report=report, from_status=previous or None, to_status=status,
            comment=comment, reason=reason, user=self.actor, reviewed_revision=report.revision,
        )
        self._transition(
            report, ReportState.ACCEPTED, AuditAction.STATUS_ASSIGNED, execution_status=status,
            status_comment=comment, status_set_by=self.actor, status_set_at=self._timestamp(),
            audit_extra={"from_status": previous, "to_status": status, "comment": comment, "reason": reason},
        )
        self._announce(
            report, "StatusAssigned", _("Статус отчёта: %(status)s.") % {"status": ExecutionStatus(status).label},
            executor_users(report.event) | User.objects.filter(observed_events__event=report.event, is_active=True),
        )
        return report

    @transaction.atomic
    def reopen(self, report):
        report = lock_report(report)
        self.authorize_review(report)
        if report.state != ReportState.ACCEPTED:
            raise WorkflowError(_("Повторно открыть можно только принятый отчёт."))
        if report.reporting_period.closed_at:
            raise WorkflowError(_("Сначала откройте отчётный период."))
        self._transition(report, ReportState.DRAFT, AuditAction.REPORT_REOPENED)
        return report

    @transaction.atomic
    def change_deadline(self, report, deadline):
        report = lock_report(report)
        self.authorize_review(report)
        if deadline and deadline < report.reporting_period.submission_opens_on:
            raise WorkflowError(_("Срок должен быть не раньше начала приёма."))
        if deadline != report.deadline_override:
            before = report.deadline_override
            self._save(report, deadline_override=deadline)
            self._audit(AuditAction.DEADLINE_CHANGED, report, {"deadline_override": {"before": before, "after": deadline}})
            notify(executor_users(report.event), "DeadlineChanged", report.event, _(
                "Изменён срок отчёта за период %(period)s по мероприятию %(code)s."
            ) % {"period": report.reporting_period, "code": report.event.code}, mail=self.mail,
                period=report.reporting_period)
        return report

    def authorize_review(self, report):
        self.actor = lock_event_actor(self.actor, report.event)[self.actor.pk]
        authorize(self.actor, partial(can_set_status, event_is_visible=True), report)

    def authorize_edit(self, event):
        self.actor = lock_event_actor(self.actor, event)[self.actor.pk]
        authorize(self.actor, partial(is_report_editor, event_is_visible=True), event)

    def _timestamp(self, now=None):
        now = self.now() if now is None else now
        return min(now, self.timestamp_ceiling) if self.timestamp_ceiling is not None else now

    def _require_editable(self, report):
        self.authorize_edit(report.event)
        error = self.editability_error(report.reporting_period, report.state)
        if error:
            raise ReportEditabilityError(error)

    @staticmethod
    def editability_error(period, state):
        if period.closed_at:
            return _("Отчётный период закрыт.")
        if state is not None and state not in OUTSTANDING_STATES:
            return _("Этот отчёт сейчас недоступен для редактирования.")

    def _transition(self, report, state, action, *, audit_extra=None, **values):
        values["state"] = state
        changes = changes_between(snapshot(report, values), {
            field: value.pk if field in {"submitted_by", "status_set_by"} else value
            for field, value in values.items()
        })
        self._save(report, **values)
        self._audit(action, report, changes | (audit_extra or {}))

    @staticmethod
    def _save(report, **values):
        for field, value in values.items():
            setattr(report, field, value)
        report.save(update_fields=[*values, "updated_at"])

    def _audit(self, action, report, changes):
        AuditLogger.record(action, report, actor=self.actor, request=self.request,
                           changes=changes | {"event_id": report.event_id})

    def _announce(self, report, kind, text, users):
        text = _("%(text)s Мероприятие %(code)s, %(period)s.") % {
            "text": text, "code": report.event.code, "period": report.reporting_period,
        }
        EventMessage.objects.create(event=report.event, body=text)
        notify(users, kind, report.event, text, mail=self.mail, period=report.reporting_period)
