from datetime import date
from hashlib import sha256
from itertools import count
from uuid import uuid4

from django.utils import timezone

from apps.accounts.models import Department, User
from apps.audit.models import AuditLog
from apps.calendar_app.models import PersonalEvent
from apps.chat.models import EventMessage
from apps.contacts.models import ImportantContact
from apps.core.enums import ExecutionStatus, ExportFormat, Half, ImportSource, Role, TargetType
from apps.core.jobs import Job
from apps.exports.models import Export, ExportAttachmentSource, ExportEventSource
from apps.imports.models import ImportBatch, ImportRow
from apps.notifications.models import DigestEntry, Notification, NotificationLog, WEEKLY_DIGEST
from apps.plan.models import Direction, Event, EventAssignee, EventObserver, StrategicPlan
from apps.reports.models import Attachment, EventReport, ReportingPeriod, ReportStatusHistory

_sequence = count(1)


def _make(model, defaults, extra):
    return model.objects.create(**(defaults | extra))


def make_department(**fields):
    index = next(_sequence)
    return _make(Department, {
        "name": f"Учебный департамент №{index}", "short_name": f"Департамент {index}",
    }, fields)


def make_user(**fields):
    defaults = {
        "email": f"employee.{next(_sequence)}@university.test", "first_name": "Мария", "last_name": "Иванова",
        "role": Role.STAFF, "password": "Университет2026",
    }
    return User.objects.create_user(**(defaults | fields))


def make_plan(**fields):
    return _make(StrategicPlan, {
        "title": "Стратегический план развития университета",
        "year_from": 2025, "year_to": 2029, "approval_ref": "34-ОД", "approved_at": date(2025, 2, 10),
    }, fields)


def make_direction(**fields):
    fields.setdefault("number", 1)
    if "strategic_plan" not in fields and "strategic_plan_id" not in fields:
        fields["strategic_plan"] = make_plan()
    return _make(Direction, {"title": "Качество образования", "color": "#2E75B6"}, fields)


def make_event(**fields):
    if "direction" not in fields and "direction_id" not in fields:
        fields["direction"] = make_direction()
    if "created_by" not in fields and "created_by_id" not in fields:
        fields["created_by"] = make_user(role=Role.DSK)
    return Event.objects.create(**(event_defaults() | fields))


def event_defaults():
    return {
        "code": f"1.2.{next(_sequence)}", "title": "Обновить образовательные программы",
        "target_type": TargetType.BINARY, "target_year": 2026, "deadline": date(2026, 9, 20),
    }


def make_event_reports(count, *, direction, created_by, period):
    # Seed read-heavy tests in batches. Set the plan FK normally derived by Event.save().
    events = Event.objects.bulk_create([
        Event(**event_defaults(), direction=direction, strategic_plan_id=direction.strategic_plan_id, created_by=created_by)
        for _ in range(count)
    ])
    return EventReport.objects.bulk_create([EventReport(event=event, reporting_period=period) for event in events])


def make_assignee(event=None, target=None, **fields):
    event = event or make_event()
    return _make(EventAssignee, {
        "event": event, "assignable": target or make_department(),
        "is_lead": not event.assignees.filter(is_lead=True).exists(),
    }, fields)


def make_observer(event=None, user=None, **fields):
    event = event or make_event()
    return _make(EventObserver, {
        "event": event, "user": user or make_user(), "added_by": event.created_by,
    }, fields)


def make_period(**fields):
    year = fields.get("year", 2026)
    month = 9 if fields.get("half", Half.FIRST) == Half.FIRST else 12
    return _make(ReportingPeriod, {
        "year": year, "half": Half.FIRST,
        "submission_opens_on": date(year, month, 1), "submission_deadline": date(year, month, 30),
    }, fields)


def make_report(event=None, period=None, **fields):
    return _make(EventReport, {
        "event": event or make_event(), "reporting_period": period or make_period(),
    }, fields)


def make_status_history(report=None, **fields):
    report = report or make_report()
    return _make(ReportStatusHistory, {
        "event_report": report, "user": report.event.created_by,
        "to_status": ExecutionStatus.DONE, "comment": "План выполнен.",
    }, fields)


def make_attachment(report=None, **fields):
    report = report or make_report()
    return Attachment.objects.create(**(attachment_defaults(report) | fields))


def attachment_defaults(report):
    return {
        "event_report": report, "uploaded_by": report.event.created_by,
        "original_name": "Приказ.pdf", "path": f"attachments/{report.pk}/{uuid4()}.pdf",
        "mime": "application/pdf", "sha256": sha256(b"%PDF-1.4").hexdigest(), "size": 8,
    }


def make_attachments(report, original_names):
    return Attachment.objects.bulk_create([
        Attachment(**(attachment_defaults(report) | {"original_name": name})) for name in original_names
    ])


def make_message(event=None, user=None, **fields):
    return _make(EventMessage, {
        "event": event or make_event(), "user": user, "body": "Согласовали отчёт с департаментом.",
    }, fields)


def make_personal_event(user=None, **fields):
    return _make(PersonalEvent, {
        "user": user or make_user(), "title": "Встреча с научным руководителем", "starts_at": timezone.now(),
    }, fields)


def make_contact(**fields):
    return _make(ImportantContact, {"title": "Служба безопасности кампуса", "phone": "1102"}, fields)


def make_audit(user=None, **fields):
    return _make(AuditLog, {
        "user": user, "action": "create", "subject_type": "event", "subject_id": "1",
        "ip": "192.0.2.42", "user_agent": "Тестовый клиент",
    }, fields)


def make_notification(user=None, **fields):
    return _make(Notification, {
        "user": user or make_user(), "kind": "AssignedToEvent", "text": "Вам назначено мероприятие.",
    }, fields)


def make_digest_entry(notification=None, event=None, **fields):
    return _make(DigestEntry, {
        "notification": notification or make_notification(kind=WEEKLY_DIGEST),
        "event": event or make_event(), "text": "Отчёт в ближайшие 14 дней.",
    }, fields)


def make_notification_log(user=None, report=None, **fields):
    return _make(NotificationLog, {
        "user": user or make_user(), "event_report": report or make_report(),
        "kind": "d-7", "sent_on": timezone.localdate(),
    }, fields)


def make_export(user=None, **fields):
    return _make(Export, {"user": user or make_user(role=Role.DSK), "format": ExportFormat.XLSX}, fields)


def record_export_sources(export, *, events=(), attachments=()):
    if events:
        ExportEventSource.objects.bulk_create([
            ExportEventSource(export=export, event_id=event.pk) for event in events
        ])
    if attachments:
        ExportAttachmentSource.objects.bulk_create([
            ExportAttachmentSource(export=export, attachment_id=attachment.pk) for attachment in attachments
        ])


def make_import_batch(user=None, **fields):
    return _make(ImportBatch, {
        "user": user or make_user(role=Role.DSK), "source_type": ImportSource.XLSX,
        "original_name": "Мероприятия.xlsx", "path": f"imports/{uuid4()}.xlsx",
    }, fields)


def make_import_row(batch=None, **fields):
    return _make(ImportRow, {
        "import_batch": batch or make_import_batch(), "row_number": 2, "raw": {"Название": "Обновить программы"},
    }, fields)


def make_job(**fields):
    return _make(Job, {"name": "send_mail"}, fields)


def make_current_period(**fields):
    from datetime import timedelta

    today = timezone.localdate()
    return make_period(**({
        "year": today.year, "half": Half.FIRST if today.month < 10 else Half.SECOND,
        "submission_opens_on": today - timedelta(days=2),
        "submission_deadline": today + timedelta(days=10),
    } | fields))
