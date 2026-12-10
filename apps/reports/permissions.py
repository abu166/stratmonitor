from apps.core.authz import has_role
from apps.core.enums import ReportState, Role
from apps.plan.models import Event
from apps.plan.permissions import can_view_event, executor_assignments

from .deadlines import DeadlineResolver
from .obligations import OUTSTANDING_STATES


def can_manage_period(user, obj=None):
    return has_role(user, Role.DSK, Role.ADMIN)


def can_view_report(user, report):
    return can_view_event(user, report.event)


def is_report_editor(user, event):
    events = Event.objects.visible_to(user).filter(pk=event.pk)
    if not has_role(user, Role.DSK):
        if not has_role(user, Role.DEPT_HEAD, Role.STAFF, Role.OFFICIAL):
            return False
        events = events.match_assignments(executor_assignments(user))
    return events.exists()


def can_edit_report(user, report):
    return (
        report.state in OUTSTANDING_STATES
        and not report.reporting_period.closed_at
        and is_report_editor(user, report.event)
    )


def can_submit_report(user, report):
    return can_edit_report(user, report) and DeadlineResolver.submissions_open(report.reporting_period)


def can_set_status(user, report):
    return has_role(user, Role.DSK) and can_view_report(user, report)


def can_return_report(user, report):
    return can_set_status(user, report) and report.state == ReportState.SUBMITTED


def can_view_attachment(user, attachment):
    return attachment.deleted_at is None and can_view_report(user, attachment.event_report)


def can_delete_attachment(user, attachment):
    return attachment.deleted_at is None and can_edit_report(user, attachment.event_report)
