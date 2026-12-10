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
from apps.reports.deadlines import DeadlineResolver
from apps.reports.files import AttachmentStorage
from apps.reports.models import ReportingPeriod
from apps.reports.workflow import ReportWorkflow


def sample_pdf():
    stream = b"BT /F1 16 Tf 50 740 Td (StratMonitor - demo evidence) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, payload in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n%s\nendobj\n" % (index, payload))
    xref = len(pdf)
    pdf.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        pdf.extend(b"%010d 00000 n \n" % offset)
    pdf.extend(b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref)
    return bytes(pdf)


def seed_reports(events, accounts, reset, paths):
    now = timezone.localtime()
    today = now.date()
    periods = {(period.year, period.half): period for period in ReportingPeriod.objects.filter(year__in=(2026, 2027))}
    comment = _("Демонстрационный отчёт о выполнении мероприятия.")
    evidence_slots = 5
    for index, event in enumerate(events):
        period = periods.get((event.target_year, Half.FIRST if event.deadline.month < 10 else Half.SECOND))
        if not period or period.closed_at or event.deleted_at:
            continue
        started = period.starts_on <= today
        add_evidence = started and evidence_slots > 0
        if add_evidence:
            evidence_slots -= 1
        existing = event.reports.filter(reporting_period=period).first()
        if existing:
            if not reset:
                continue
            if existing.executor_comment == comment:
                reset_demo_report(existing)
            elif not is_empty_draft(existing):
                continue
        submitted_on = period.submission_deadline + timedelta(days=index % 2)
        submitted_at = min(now, timezone.make_aware(datetime.combine(submitted_on, time(11))))
        workflow = ReportWorkflow(accounts["dsk"], now=lambda: submitted_at, mail=False)
        report = workflow.get_or_create(event, period)
        if not started:
            continue
        report = workflow.save_draft(
            report, actual_binary=index % 2 == 0, actual_value=event.target_value, executor_comment=comment,
        )
        if add_evidence:
            upload = SimpleUploadedFile(_("Подтверждение.pdf"), sample_pdf(), content_type="application/pdf")
            AttachmentStorage.store_many(report, [AttachmentStorage.validate(upload)], accounts["dsk"], paths=paths)
        outcome = index % 7 if DeadlineResolver.submissions_open(period, today) else 0
        if outcome >= 1:
            report = workflow.submit(report)
        if outcome == 2:
            workflow.return_for_rework(report, _("Дополните пояснение по результатам."))
        elif outcome >= 3:
            workflow.assign_status(report, ExecutionStatus.values[outcome - 3], comment=_("Итоги рассмотрены ДСК."))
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
    report.delete()


def seed_personal_events(accounts, reset):
    start = timezone.localtime().replace(hour=10, minute=0, second=0, microsecond=0) + timedelta(days=1)
    for alias, title in (
        ("dsk", _("Обсудить итоги отчётного периода")),
        ("head.science", _("Встреча научного совета")),
        ("staff.science", _("Подготовить материалы лаборатории")),
    ):
        write = PersonalEvent.objects.update_or_create if reset else PersonalEvent.objects.get_or_create
        write(user=accounts[alias], title=title, defaults={
            "starts_at": start, "ends_at": start + timedelta(hours=1),
            "remind_at": start - timedelta(minutes=30), "reminded_at": None,
        })
