"""Local, disposable performance baseline for the production URL configuration."""
import gc
import hashlib
import io
import json
import logging
import os
import secrets
import sys
from collections import Counter
from datetime import date, datetime, time, timedelta
from importlib import import_module
from itertools import batched
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

BENCH_DIR = Path(__file__).resolve().parent
ARTIFACTS = BENCH_DIR / "after"
ARTIFACTS.mkdir(exist_ok=True)
sys.path.insert(0, str(BENCH_DIR.parents[1]))
os.environ.update(DJANGO_SETTINGS_MODULE="config.settings", DEBUG="False", POSTGRES_DB="",
                  SECRET_KEY=secrets.token_urlsafe(64), ALLOW_SQLITE_IN_PRODUCTION="True")

import django
from django.apps import apps
from django.conf import settings
from django.core import signing
from django.core.management import call_command
from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

django.setup()

from docx import Document
from openpyxl import Workbook

from apps.accounts.models import Department, User
from apps.audit.models import AuditLog, EventAuditLink
from apps.audit.pagination import CURSOR_SALT
from apps.calendar_app.models import PersonalEvent
from apps.chat.models import EventMessage
from apps.contacts.models import ImportantContact
from apps.core.enums import AuditAction, ExecutionStatus, Half, ImportStatus, JobStatus, Role, ReportState, TargetType
from apps.core.jobs import Job, run_job
from apps.exports.models import Export
from apps.imports.models import ImportBatch
from apps.imports.preview import ImportPreview
from apps.imports.services import save_mapping
from apps.notifications.models import WEEKLY_DIGEST, DigestEntry, Notification
from apps.notifications.permissions import latest_notifications, visible_notifications
from apps.plan.models import Direction, Event, EventAssignee, EventObserver, StrategicPlan
from apps.plan.visibility import assignment_types
from apps.reports.models import Attachment, EventReport, ReportingPeriod, ReportStatusHistory

N = 400
BATCH = 2000
ALIASES = {"dsk": Role.DSK, "admin": Role.ADMIN, "leader": Role.LEADERSHIP, "rector": Role.OFFICIAL,
           "head": Role.DEPT_HEAD, "staff": Role.STAFF}
HDR = ["Код", "Название", "Направление", "Исполнители", "Цель", "Единица", "Срок", "Факт", "Статус", "Комментарий"]
KEYS = "code title direction executors target unit deadline actual status comment".split()


def bulk(model, rows):
    return model.objects.bulk_create(rows, batch_size=BATCH)


def clocked_bulk(model, rows, stamp):
    with patch.object(timezone, "now", lambda: stamp):
        return bulk(model, rows)


def at(day):
    return timezone.make_aware(datetime.combine(day, time(11)))


def pdf_bytes():
    parts = [b"%PDF-1.4\n"]
    objects = (b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] >>")
    offsets = []
    for i, value in enumerate(objects, 1):
        offsets.append(sum(map(len, parts)))
        parts.append(f"{i} 0 obj\n".encode() + value + b"\nendobj\n")
    xref = sum(map(len, parts))
    parts.append(b"xref\n0 4\n0000000000 65535 f \n")
    parts.extend(f"{offset:010} 00000 n \n".encode() for offset in offsets)
    parts.append(f"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return b"".join(parts)


def seed(root):
    today = timezone.localdate()
    year = today.year
    departments = bulk(Department, [
        Department(name=f"Департамент {i:02}", short_name=f"ДП{i:02}") for i in range(40)
    ])
    users = bulk(User, [
        User(email=f"{name}@perf.test", first_name="Алекс", last_name=name.title(), role=role,
             department=departments[0] if name in {"head", "staff"} else None, password="!")
        for name, role in ALIASES.items()
    ] + [
        User(email=f"person{i}@perf.test", first_name=f"Сотрудник {i}", last_name=f"Фамилия {i:03}",
             position="Сотрудник университета", phone_internal=str(1000 + i), password="!",
             department=departments[i % 40], role=Role.DEPT_HEAD if 1 <= i < 40 else
             Role.OFFICIAL if 40 <= i < 45 else Role.STAFF)
        for i in range(594)
    ])
    roles = dict(zip(ALIASES, users[:6], strict=True))
    for i, department in enumerate(departments):
        department.head_user = roles["head"] if i == 0 else users[6 + i]
    Department.objects.bulk_update(departments, ["head_user"])

    plan = StrategicPlan.objects.create(title="Стратегический план университета", year_from=year - 4,
                                        year_to=year, approval_ref="№ 1", approved_at=date(year - 4, 1, 1))
    directions = bulk(Direction, [
        Direction(strategic_plan=plan, number=i, title=f"Направление {i}", color="#2E75B6") for i in range(1, 6)
    ])
    periods = bulk(ReportingPeriod, [
        ReportingPeriod(year=y, half=h, starts_on=date(y, 1 if h == Half.FIRST else 10, 1),
                        ends_on=date(y, 9, 30) if h == Half.FIRST else date(y, 12, 31),
                        submission_opens_on=date(y, 1 if h == Half.FIRST else 10, 1),
                        submission_deadline=(today.replace(day=21) if y == year and
                                             h == (Half.FIRST if today.month <= 9 else Half.SECOND)
                                             else date(y, 9, 30) if h == Half.FIRST else date(y, 12, 31)),
                        closed_at=at(today) if y < year else None)
        for y in range(year - 9, year + 1) for h in Half
    ])
    current = next(p for p in periods if p.starts_on <= today <= p.ends_on)
    events = bulk(Event, [
        Event(direction=directions[i % 5], code=f"{i % 5 + 1}.{i:03}", title=f"Мероприятие университета {i:03}",
              target_type=TargetType.PERCENT, target_value=100, unit="%", target_year=year - (i // 5) % 5,
              deadline=(today.replace(day=1) + timedelta(days=i % 28)) if i < 160 else
              date(year - (i // 5) % 5, 1 + i % 12, 1 + i % 28), created_by=roles["dsk"])
        for i in range(N)
    ])
    department_type, user_type = assignment_types()
    bulk(EventAssignee, [
        EventAssignee(event=event, assignable_type=department_type, assignable_id=departments[(i + shift) % 40].pk,
                      responsible_user=roles["staff"] if (i + shift) % 40 == 0 and i % 3 != 1
                      else users[6 + 80 + (i + shift) % 40], is_lead=shift == 0)
        for i, event in enumerate(events) for shift in ((0, 1, 2) if i % 7 == 0 or (i + 2) % 40 == 0 else (0, 1))
    ] + [
        EventAssignee(event=event, assignable_type=user_type,
                      assignable_id=roles["rector"].pk if i % 5 == 0 else users[6 + 40 + i % 5].pk)
        for i, event in enumerate(events) if i % 4 == 0 or i % 5 == 0
    ])
    bulk(EventObserver, [
        EventObserver(event=event, user=user, added_by=roles["dsk"])
        for i, event in enumerate(events)
        for user in ([roles["admin"]] if i % 11 == 0 else []) + ([roles["staff"]] if i % 9 == 0 else [])
    ])

    report_rows = []
    for p, period in enumerate(periods):
        for i, event in enumerate(events):
            state = (ReportState.DRAFT, ReportState.RETURNED, ReportState.SUBMITTED,
                     *([ReportState.ACCEPTED] * 5))[(i + p) % 8]
            if event.pk == events[0].pk and period == current:
                state = ReportState.DRAFT
            submitted = state in {ReportState.SUBMITTED, ReportState.ACCEPTED}
            status = ExecutionStatus.values[(i // 8 + p // 2) % 4] if state == ReportState.ACCEPTED else None
            due = period.submission_deadline + timedelta(days=(i % 5) - 2) if i % 12 == 0 else None
            effective = due or period.submission_deadline
            late = i % 5 == 0
            report_rows.append(EventReport(event=event, reporting_period=period, state=state, actual_value=i % 101,
                                          executor_comment="Комментарий исполнителя по мероприятию.",
                                          execution_status=status, status_comment="Комментарий ДСК." if status else "",
                                          submitted_at=at(effective + timedelta(days=2 if late else -3)) if submitted else None,
                                          submitted_deadline=effective if submitted else None, deadline_override=due,
                                          submitted_late=late if submitted else None,
                                          submitted_by=users[6 + i % 594] if submitted else None,
                                          status_set_by=roles["dsk"] if status else None))
    reports = bulk(EventReport, report_rows)
    bulk(ReportStatusHistory, [
        ReportStatusHistory(event_report=r, to_status=r.execution_status, user=roles["dsk"], comment=r.status_comment)
        for r in reports if r.execution_status
    ])
    attachments = []
    pdf = pdf_bytes()
    digest = hashlib.sha256(pdf).hexdigest()
    for i in range(15_000):
        report = reports[i % len(reports)]
        relative = Path("attachments") / str(report.pk) / f"{i:032x}.pdf"
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pdf)
        attachments.append(Attachment(event_report=report, path=relative.as_posix(),
                                      original_name=f"Доказательство {i:05}.pdf", mime="application/pdf",
                                      sha256=digest, size=len(pdf), uploaded_by=users[i % len(users)]))
    bulk(Attachment, attachments)

    for j in range(0, 50_000, BATCH):
        clocked_bulk(EventMessage, [
            EventMessage(event=events[0 if i % 10 == 0 else (i // 10 * 13 + i) % N],
                         user=roles["dsk"] if i % 15 else None, body=f"Сообщение {i} по мероприятию.")
            for i in range(j, j + BATCH)
        ], at(today - timedelta(days=(50_000 - j) // BATCH)))
    for j in range(0, 100_000, BATCH):
        stamp = at(today - timedelta(days=(100_000 - j) // BATCH))
        clocked_bulk(Notification, [
            Notification(user=users[(i // 8) % 6 if i % 8 == 0 else (i * 13) % len(users)],
                         kind="NewChatMessage", event=events[(i // 40 * 17 + i) % N] if i % 7 else None,
                         text=f"Уведомление {i} о мероприятии", read_at=stamp if (i // 7) % 3 else None)
            for i in range(j, j + BATCH)
        ], stamp)
    actions = (AuditAction.UPDATE, AuditAction.CREATE, AuditAction.LOGIN, AuditAction.REPORT_SAVED,
               AuditAction.REPORT_SUBMITTED, AuditAction.STATUS_ASSIGNED)
    for j in range(0, 200_000, BATCH):
        stamp = at(today - timedelta(days=(200_000 - j) // BATCH))
        clocked_bulk(AuditLog, [
            AuditLog(user=users[(i * 17) % len(users)], action=actions[(i // 7) % len(actions)],
                     subject_type="event" if i % 4 == 0 else "eventreport",
                     subject_id=str(events[(i // 5 * 17 + i) % N].pk if i % 4 == 0 else reports[i % len(reports)].pk),
                     changes={"event_id": events[(i // 5 * 17 + i) % N].pk,
                              "state": {"before": "draft", "after": "submitted"}}, user_agent="perf-review")
            for i in range(j, j + BATCH)
        ], stamp)
    import_module("apps.audit.migrations.0004_eventauditlink_auditlog_audit_action_recent_and_more").backfill_event_links(
        apps, SimpleNamespace(connection=connection),
    )
    bulk(PersonalEvent, [
        PersonalEvent(user=user, title=f"Личное событие {i}", starts_at=at(today + timedelta(days=i - 3)))
        for user in users for i in range(10)
    ])
    bulk(ImportantContact, [ImportantContact(title=f"Служба {i}", phone=f"123-{i}") for i in range(12)])
    return roles, events, periods, current, departments, plan


RESULTS = []
DETAILS = {}


def measure(name, role, fn, expected=None, *, read=True):
    samples = []
    details = []
    result = None
    # Prime request templates and database pages before the three recorded reads.
    for _ in range(4 if read else 1):
        calls = Counter()
        sql_ms = Counter()
        params_by_sql = {}

        def count(execute, sql, params, many, context):
            start = perf_counter()
            try:
                return execute(sql, params, many, context)
            finally:
                calls[sql] += 1
                sql_ms[sql] += (perf_counter() - start) * 1000
                params_by_sql[sql] = params if not many else []

        gc.collect()
        with connection.execute_wrapper(count):
            start, cpu = perf_counter(), process_time()
            result = fn()
            elapsed = (perf_counter() - start) * 1000
            cpu_ms = (process_time() - cpu) * 1000
        status, size = result if isinstance(result, tuple) else (None, None)
        if expected is not None and status != expected:
            raise AssertionError(f"{name}/{role}: expected {expected}, got {status}")
        samples.append({"queries": sum(calls.values()), "ms": round(elapsed, 3), "cpu_ms": round(cpu_ms, 3),
                        "sql_ms_execute": round(sum(sql_ms.values()), 3), "status": status, "bytes": size})
        details.append([{"n": calls[sql], "execute_ms": round(sql_ms[sql], 3), "sql": sql,
                         "sample_params": list(params_by_sql[sql] or [])[:15]}
                        for sql in sorted(calls, key=lambda s: (calls[s], sql_ms[s]), reverse=True)[:25]])
    samples = samples[1:] if read else samples
    middle = sorted(range(len(samples)), key=lambda i: samples[i]["ms"])[len(samples) // 2]
    entry = {"case": name, "role": role, **samples[middle], "samples": samples}
    RESULTS.append(entry)
    DETAILS[f"{name}/{role}"] = details[-len(samples) + middle]
    print(f"{name:25} {role:8} {entry['queries']:>3} {entry['ms']:>10.2f} ms {status or ''}", flush=True)
    save_results()


def save_results():
    (ARTIFACTS / "results.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    (ARTIFACTS / "sql.json").write_text(json.dumps(DETAILS, ensure_ascii=False, default=str, indent=1))


def response_size(response):
    if response.streaming:
        return response.status_code, sum(len(chunk) for chunk in response.streaming_content)
    return response.status_code, len(response.content)


def mapped_import(root, roles, events, depts, plan, period, kind, count):
    user = roles["dsk"]
    relative = Path("imports") / str(user.pk) / f"{uuid4()}.{kind}"
    destination = root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    rows = [HDR]
    for idx in range(count):
        event = events[idx % N]
        rows.append([event.code if idx < N else f"9.{idx:04}", event.title,
                     event.direction_id, depts[idx % 40].short_name, "100", "%",
                     period.submission_deadline.strftime("%d.%m.%Y"), "80", "В работе", "Комментарий"])
    if kind == "xlsx":
        workbook = Workbook(write_only=True)
        sheet = workbook.create_sheet("Мероприятия")
        for row in rows:
            sheet.append(row)
        workbook.save(destination)
    else:
        document = Document()
        table = document.add_table(rows=0, cols=len(HDR))
        for row in rows:
            for cell, value in zip(table.add_row().cells, row, strict=True):
                cell.text = str(value)
        document.save(destination)
    batch = ImportBatch.objects.create(user=user, original_name=f"import-{count}.{kind}", path=relative.as_posix(), source_type=kind)
    save_mapping(user, batch, HDR, 0, {"plan": plan, "period": period}, dict(zip(KEYS, range(len(HDR)), strict=True)), queue_preview=count > 200)
    batch.refresh_from_db()
    return batch


def benchmark(root, roles, events, periods, current, departments, plan):
    today = timezone.localdate()
    event = events[0]
    latest_id = event.messages.order_by("-pk").values_list("pk", flat=True).first()
    print("Visible events", {role: Event.objects.visible_to(user).count() for role, user in roles.items()}, flush=True)
    print("DB counts", {m.__name__: m.objects.count() for m in
                        (Department, User, Event, ReportingPeriod, EventReport, Attachment, AuditLog, EventMessage, Notification)},
          "hot thread", event.messages.count(), flush=True)
    clients = {role: Client(HTTP_HOST="perf.test") for role in roles}
    for role, client in clients.items():
        client.force_login(roles[role])

    def get(role, name, route, query=None, authorized=True, route_args=()):
        url = reverse(route, args=route_args)
        measure(name, role, lambda: response_size(clients[role].get(url, query or {}, secure=True)),
                200 if authorized else 403)

    can_files = {"dsk", "leader"}
    audit_anchor = AuditLog.objects.values_list("created_at", "pk")[174974]
    deep_cursor = signing.dumps(("older", audit_anchor[0].isoformat(), audit_anchor[1]), salt=CURSOR_SALT)
    skip_pages = "--resume-after-pages" in sys.argv or "--resume-before-exports" in sys.argv
    for role, user in (() if skip_pages else roles.items()):
        get(role, "Dashboard / analytics", "home")
        get(role, "Dashboard filtered", "home", {"period": current.pk, "department": departments[0].pk})
        get(role, "Events page 1", "plan:index")
        get(role, "Events filtered + p2", "plan:index",
            {"q": "мероприятие", "period": current.pk, "plan_year": today.year, "sort": "deadline", "page": 2})
        get(role, "Events unit + period", "plan:index", {"department": departments[0].pk, "period": current.pk})
        get(role, "Event detail / report", "plan:detail", route_args=(event.pk,))
        get(role, "Report form / selected", "plan:detail", {"tab": "report", "period": current.pk}, route_args=(event.pk,))
        get(role, "Event history", "plan:detail", {"tab": "history"}, route_args=(event.pk,))
        get(role, "Event documents", "plan:detail", {"tab": "documents"}, route_args=(event.pk,))
        get(role, "Event journal", "plan:detail", {"tab": "journal"}, route_args=(event.pk,))
        get(role, "Review queue", "review", authorized=role == "dsk")
        get(role, "Review period + unit", "review", {"period": current.pk, "department": departments[0].pk},
            authorized=role == "dsk")
        get(role, "My tasks", "plan:tasks", authorized=role in {"rector", "head", "staff"})
        get(role, "Calendar month", "calendar", {"month": today.strftime("%Y-%m")})
        get(role, "Chat thread latest", "plan:detail", {"tab": "chat"}, route_args=(event.pk,))
        get(role, "Chat thread older", "plan:detail", {"tab": "chat", "before": latest_id - 100},
            route_args=(event.pk,))
        get(role, "Chat poll idle", "plan:chat:updates", {"after": latest_id}, route_args=(event.pk,))
        get(role, "Chat poll backlog", "plan:chat:updates", {"after": 0}, route_args=(event.pk,))
        get(role, "Contacts staff p2", "contacts", {"tab": "staff", "page": 2})
        get(role, "Contacts departments", "contacts", {"tab": "departments"})
        get(role, "Contacts important", "contacts", {"tab": "important"})

        def bell():
            queryset = visible_notifications(user, include_digest_entries=False)
            unread = queryset.filter(read_at__isnull=True).count()
            items = latest_notifications(user, queryset)
            assert unread and len(items) == 10
            return None, len(items)

        measure("Notifications bell data", role, bell)
        get(role, "Admin users", "adminpanel:users", {"page": 2}, authorized=role == "admin")
        get(role, "Audit page 1", "adminpanel:audit", authorized=role in {"dsk", "admin"})
        get(role, "Audit date + action", "adminpanel:audit",
            {"date_from": str(today - timedelta(days=30)), "date_to": str(today), "action": AuditAction.UPDATE},
            authorized=role in {"dsk", "admin"})
        get(role, "Audit deep page", "adminpanel:audit", {"cursor": deep_cursor}, authorized=role in {"dsk", "admin"})
        get(role, "Export list empty", "exports", authorized=role in can_files)
        get(role, "Import list empty", "imports", authorized=role == "dsk")

    import_cases = (("xlsx", 400), ("xlsx", 5000), ("docx", 400))
    for kind, count in (() if "--resume-before-exports" in sys.argv else import_cases):
        batch = mapped_import(root, roles, events, departments, plan, current, kind, count)
        for role in ALIASES:
            url = reverse("import_generate_preview", args=[batch.pk])
            values = {"mapping_key": batch.summary["mapping_key"]}
            measure(f"Import build {kind} {count}", role,
                    lambda: response_size(clients[role].post(url, values, secure=True)),
                    302 if role == "dsk" else 403, read=False)
            if role == "dsk":
                batch.refresh_from_db()
                job = Job.objects.get(pk=batch.summary["work_job"], status=JobStatus.QUEUED)
                get(role, f"Import wait {kind} {count}", "import_wait", route_args=(batch.pk,))
                measure(f"Import worker {kind} {count}", role, lambda: run_job(job.pk), read=False)
                batch.refresh_from_db()
                assert batch.status == ImportStatus.PREVIEWED and batch.rows.count() == count, batch.summary
            get(role, f"Import view {kind} {count}", "import_preview", {"page": 2},
                authorized=role == "dsk", route_args=(batch.pk,))

    for kind in ("xlsx", "docx", "zip"):
        for role in ALIASES:
            user = roles[role]
            values = {"format": kind, "token": str(uuid4()), "start": str(periods[0].starts_on), "end": str(periods[-1].ends_on)}
            measure(f"Export {kind} enqueue", role,
                    lambda: response_size(clients[role].post(reverse("exports"), values, secure=True)),
                    302 if role in can_files else 403, read=False)
            if role not in can_files:
                continue
            export = Export.objects.filter(user=user).latest("pk")
            job = Job.objects.filter(name="generate_export").latest("pk")
            assert job.payload["export_id"] == export.pk and job.status == JobStatus.QUEUED

            def worker():
                run_job(job.pk)

            measure(f"Export {kind} worker", role, worker, read=False)
            export.refresh_from_db()
            assert export.status == JobStatus.DONE, export.error
            assert export.sources_recorded and export.event_sources.count() == N and export.attachment_sources.count() == 15_000
            get(role, f"Export {kind} download", "export_download", route_args=(export.pk,))
    for role in can_files:
        get(role, "Export list 3 done", "exports")

    # Exercise preview branches omitted by standard rows, independently of workbook parsing.
    def preview_variant(kind):
        raw = []
        for idx, row in enumerate(events, 2):
            if kind == "target changes":
                raw.append((idx, {"code": row.code, "unit": "тг", "actual": "80"}))
            else:
                raw.append((idx, {"code": row.code, "executors": departments[(idx - 2) % 40].short_name,
                                  "status": "В работе"}))
        return None, len(ImportPreview(roles["dsk"], plan, current).rows(raw))

    for variant in ("target changes", "status only"):
        measure(f"Import rows / {variant}", "dsk", lambda: preview_variant(variant))

    digest = Notification.objects.create(user=roles["dsk"], kind=WEEKLY_DIGEST, text="Еженедельная сводка")
    bulk(DigestEntry, [
        DigestEntry(notification=digest, event=item, period=current, text=f"Срок отчёта · {item.code}")
        for item in events
    ])
    get("dsk", "Contacts with 400-entry digest", "contacts", {"tab": "staff", "page": 2})
    audit = AuditLog.objects.all()
    stamp = at(today - timedelta(days=30)).replace(hour=0)
    notification_qs = visible_notifications(roles["dsk"], include_digest_entries=False)
    checks = {
        "audit_sort": audit[:25],
        "audit_deep_page": audit[174975:175000],
        "audit_action_choices": audit.order_by("action").values_list("action", flat=True).distinct(),
        "audit_action_date_filter": audit.filter(action=AuditAction.UPDATE, created_at__date__gte=stamp.date())[:25],
        "audit_action_range_filter": audit.filter(action=AuditAction.UPDATE, created_at__gte=stamp)[:25],
        "audit_action_date_count_input": audit.filter(action=AuditAction.UPDATE, created_at__date__gte=stamp.date()).order_by().values("pk"),
        "audit_event_journal": EventAuditLink.objects.filter(event=event).select_related("audit__user").order_by("-created_at", "-audit_id")[:25],
        "chat_poll": EventMessage.objects.filter(event=event, pk__gt=latest_id).select_related("user").order_by("pk")[:100],
        "notification_recent": notification_qs[:10],
        "notification_unread_count_input": notification_qs.filter(read_at__isnull=True).order_by().values("pk"),
        "event_deadline": Event.objects.visible_to(roles["dsk"]).filter(deadline__range=(today, today + timedelta(days=10))),
        "review_period": EventReport.objects.filter(reporting_period=current, state=ReportState.SUBMITTED).order_by("submitted_at", "pk")[:25],
    }
    (ARTIFACTS / "plans.json").write_text(json.dumps({name: queryset.explain() for name, queryset in checks.items()}, indent=2))


def main():
    logging.disable(logging.CRITICAL)
    resume = {
        "--resume-after-pages": ("Import list empty", "staff"),
        "--resume-before-exports": ("Import view docx 400", "staff"),
    }
    for option, (case, role) in resume.items():
        if option in sys.argv:
            records = json.loads((ARTIFACTS / "results.json").read_text())
            index = next(i for i, item in enumerate(records) if (item["case"], item["role"]) == (case, role))
            retained = records[:index + 1]
            trace = json.loads((ARTIFACTS / "sql.json").read_text())
            RESULTS.extend(retained)
            DETAILS.update({f"{item['case']}/{item['role']}": trace[f"{item['case']}/{item['role']}"] for item in retained})
            break
    keep_on_error = "--keep-on-error" in sys.argv
    with TemporaryDirectory(dir=ARTIFACTS, prefix="fixture-", delete=not keep_on_error) as temporary:
        work = Path(temporary)
        root = work / "private"
        root.mkdir()
        settings.DATABASES["default"]["NAME"] = str(work / "benchmark.sqlite3")
        if connection.settings_dict["NAME"] != str(work / "benchmark.sqlite3") or connection.vendor != "sqlite":
            raise RuntimeError("Refusing to use a database outside the disposable SQLite fixture")
        with override_settings(
            ALLOWED_HOSTS=["perf.test"], STORAGE_PRIVATE_ROOT=root, JOBS_EAGER=False,
            STORAGES={"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                      "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            FILE_UPLOAD_TEMP_DIR=work,
        ):
            call_command("migrate", interactive=False, verbosity=0)
            benchmark(root, *seed(root))
            connection.close()
        if keep_on_error:
            rmtree(work)


if __name__ == "__main__":
    main()
