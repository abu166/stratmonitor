from datetime import datetime, time, timedelta
from functools import partial

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.calendar_app.models import PersonalEvent
from apps.chat.models import EventMessage
from apps.core.enums import ExecutionStatus, Half, ReportState
from apps.notifications.models import Notification
from apps.notifications.services import notify
from apps.reports.files import AttachmentStorage
from apps.reports.models import ReportingPeriod
from apps.reports.workflow import ReportWorkflow

from .demo_evidence import sample_pdf


DEMO_CLOCK = datetime(2028, 1, 2, 11, tzinfo=timezone.get_default_timezone())


def seed_reports(events, accounts, reset, paths, *, now):
    periods = {(period.year, period.half): period for period in ReportingPeriod.objects.filter(year__in=(2026, 2027))}
    comment = _("Демонстрационный отчёт о выполнении мероприятия.")
    evidence_slots = 5
    for index, event in enumerate(events):
        period = periods.get((event.target_year, Half.FIRST if event.deadline.month < 10 else Half.SECOND))
        if not period or period.closed_at or event.deleted_at:
            continue
        existing = event.reports.filter(reporting_period=period).first()
        if existing:
            if not reset:
                continue
            if existing.executor_comment == comment:
                reset_demo_report(existing)
            elif not is_empty_draft(existing):
                continue
        submitted_on = period.submission_deadline + timedelta(days=index % 2)
        simulated = min(DEMO_CLOCK, timezone.make_aware(datetime.combine(submitted_on, time(11))))
        simulated = max(simulated, timezone.make_aware(datetime.combine(period.submission_opens_on, time(11))))
        # Validate against the simulated submission window and cap recorded timestamps at run time.
        workflow = ReportWorkflow(accounts["dsk"], now=lambda: simulated, mail=False, timestamp_ceiling=now)
        report = workflow.get_or_create(event, period)
        report = workflow.save_draft(
            report, actual_binary=index % 2 == 0, actual_value=event.target_value, executor_comment=comment,
        )
        if evidence_slots:
            evidence_slots -= 1
            upload = SimpleUploadedFile(_("Подтверждение.pdf"), sample_pdf(), content_type="application/pdf")
            AttachmentStorage.store_many(report, [AttachmentStorage.validate(upload)], accounts["dsk"], paths=paths)
        outcome = index % 7
        if outcome >= 1:
            report = workflow.submit(report)
        if outcome == 2:
            workflow.return_for_rework(report, _("Дополните пояснение по результатам."))
        elif outcome >= 3:
            workflow.assign_status(
                report, ExecutionStatus.values[outcome - 3], comment=_("Итоги рассмотрены ДСК."),
            )
        if index < 6:
            author = accounts["leader"]
            EventMessage.objects.get_or_create(event=event, user=author, body=_("Спасибо за обновление отчёта."))
            if not Notification.objects.filter(user=author, event=event, kind="NewChatMessage").exists():
                notify([author], "NewChatMessage", event, _("Доступны сообщения по мероприятию %(code)s.") % {"code": event.code})


def is_empty_draft(report):
    return (
        report.state == ReportState.DRAFT
        and report.actual_value is None
        and report.actual_binary is None
        and not any((report.executor_comment, report.deadline_override, report.submitted_at,
                     report.returned_at, report.execution_status, report.status_set_at))
        and not report.attachments.exists()
    )


def reset_demo_report(report):
    # The workflow's demo messages carry a deterministic event and period suffix.
    suffix = _("Мероприятие %(code)s, %(period)s.") % {
        "code": report.event.code, "period": report.reporting_period,
    }
    report.event.messages.filter(user__isnull=True, body__endswith=suffix).delete()
    Notification.objects.filter(
        event=report.event, text__endswith=suffix, kind__in=("ReportSubmitted", "ReportReturned", "StatusAssigned"),
    ).delete()
    root = settings.STORAGE_PRIVATE_ROOT.resolve()
    directory = root / "attachments" / str(report.pk)
    for stored in report.attachments.values_list("path", flat=True):
        path = (root / stored).resolve()
        if path.is_relative_to(directory):
            transaction.on_commit(partial(path.unlink, missing_ok=True), robust=True)
    # Explicit demo reset removes the generated children before the protected parent.
    for attachment in report.attachments.order_by("-version", "-pk"):
        attachment.delete()
    report.status_history.all().delete()
    report.delete()


def seed_personal_events(accounts, reset, *, now):
    end = min(DEMO_CLOCK, now)
    start = end - timedelta(hours=1)
    for alias, title in (
        ("dsk", _("Обсудить итоги отчётного периода")),
        ("head.science", _("Встреча научного совета")),
        ("staff.science", _("Подготовить материалы лаборатории")),
    ):
        write = PersonalEvent.objects.update_or_create if reset else PersonalEvent.objects.get_or_create
        write(user=accounts[alias], title=title, defaults={
            "starts_at": start, "ends_at": end,
            "remind_at": start - timedelta(minutes=30), "reminded_at": None,
        })
