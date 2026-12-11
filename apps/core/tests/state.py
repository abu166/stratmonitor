from apps.audit.models import AuditLog
from apps.chat.models import EventMessage
from apps.core.jobs import Job
from apps.notifications.models import Notification, NotificationLog
from apps.plan.models import Event, EventAssignee, EventObserver
from apps.reports.models import Attachment, EventReport, ReportStatusHistory

STALE_REVISION = "Запись изменилась, пока вы её редактировали. Обновите страницу и проверьте актуальные данные."

EFFECTS = (AuditLog, EventMessage, Job, Notification, NotificationLog)
REPORT_ROWS = (EventReport, ReportStatusHistory, Attachment)
PLAN_ROWS = (Event, EventAssignee, EventObserver)


def persisted_state(*models, root=None):
    """Compare values as well as row membership, including child and side-effect rows."""
    state = {model: list(model.objects.order_by("pk").values()) for model in (*models, *EFFECTS)}
    if root is not None:
        state["files"] = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
    return state


AUDIT_REQUEST = {"REMOTE_ADDR": "192.0.2.81", "HTTP_USER_AGENT": "Проверка аудита"}


def assert_audit(test, actor, subject, action, changes, when, *, previous_pk=0):
    entry = AuditLog.objects.get(pk__gt=previous_pk, action=action, subject_type=subject._meta.model_name,
                                 subject_id=str(subject.pk))
    test.assertEqual((entry.user_id, entry.changes, entry.ip, entry.user_agent, entry.created_at),
                     (actor.pk, changes, AUDIT_REQUEST["REMOTE_ADDR"], AUDIT_REQUEST["HTTP_USER_AGENT"], when))
