from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.tests.form_client import FormClient
from apps.audit.models import AuditLog
from apps.audit.services import AuditLogger
from apps.core.enums import AuditAction, ExecutionStatus, Half, ReportState, Role, TargetType
from apps.core.tests.factories import (
    make_assignee, make_attachment, make_department, make_direction, make_event, make_observer, make_period, make_report, make_status_history, make_user,
)
from apps.core.tests.state import AUDIT_REQUEST, PLAN_ROWS, REPORT_ROWS, assert_audit, persisted_state
from apps.plan.models import Event
from apps.plan.queries import search_events
from apps.plan.visibility import assignment_types


class EventViewsTests(TestCase):
    client_class = FormClient

    @classmethod
    def setUpTestData(cls):
        cls.department, cls.other = make_department(), make_department()
        cls.staff = make_user(department=cls.department)
        cls.stranger = make_user(department=cls.other)
        cls.head = make_user(role=Role.DEPT_HEAD, department=cls.department)
        cls.dsk = make_user(role=Role.DSK)
        cls.admin = make_user(role=Role.ADMIN)
        cls.official = make_user(role=Role.OFFICIAL)
        cls.direction = make_direction()
        cls.event = make_event(direction=cls.direction, code="1.5.1",
                               title="Провести внешнюю оценку обучения", created_by=cls.dsk)
        cls.assignment = make_assignee(cls.event, cls.department, responsible_user=cls.staff)

    def event_data(self, code="1.8.3"):
        return {
            "code": code, "title": "Организовать обучение преподавателей", "direction": self.direction.pk,
            "target_type": TargetType.PERCENT, "target_value": "75,00", "unit": "%", "target_year": 2026,
            "deadline": "2026-07-30", "observers": [self.stranger.pk],
            "assignments-TOTAL_FORMS": 2, "assignments-INITIAL_FORMS": 0,
            "assignments-0-department": self.department.pk, "assignments-0-responsible_user": self.staff.pk,
            "assignments-0-is_lead": "on", "assignments-1-official": self.official.pk,
        }

    def test_scoped_list_detail_and_child_lookups(self):
        period = make_period()
        report = make_report(self.event, period, executor_comment="PRIVATE-REPORT-118")
        evidence = make_attachment(report, original_name="PRIVATE-EVIDENCE-119.pdf")
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=root))
        file = root / evidence.path
        file.parent.mkdir(parents=True)
        file.write_bytes(b"%PDF-private-evidence-bytes")
        history = make_status_history(report, comment="PRIVATE-HISTORY-120")
        audit = AuditLogger.record(AuditAction.UPDATE, self.event, changes={"title": "PRIVATE-AUDIT-121"})
        markers = (self.event.title, report.executor_comment, evidence.original_name,
                   history.comment, audit.changes["title"])
        self.client.force_login(self.stranger)
        detail, edit, delete = (reverse(f"plan:{name}", args=[self.event.pk]) for name in ("detail", "edit", "delete"))
        responsible = reverse("plan:responsible", args=[self.event.pk, self.assignment.pk])
        download, delete_attachment = (reverse(f"plan:reports:{name}", args=[self.event.pk, evidence.pk])
                                       for name in ("download", "delete_attachment"))
        result = self.client.get(reverse("plan:index"), {"q": self.event.code})
        self.assertEqual(list(result.context["page"]), [])
        self.assertNotContains(result, self.event.title)
        before = persisted_state(*PLAN_ROWS, *REPORT_ROWS, root=root)
        for url in (detail, edit, delete, responsible, download, *(detail + f"?tab={tab}" for tab in
                                                                    ("history", "documents", "journal"))):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertFalse(response.streaming)
                for marker in markers:
                    self.assertNotContains(response, marker, status_code=404)
        self.client.force_login(self.dsk)
        self.assertContains(self.client.get(detail, {"period": period.pk}), report.executor_comment)
        self.assertContains(self.client.get(detail, {"tab": "documents", "period": period.pk}), evidence.original_name)
        self.assertContains(self.client.get(detail, {"tab": "history"}), history.comment)
        self.assertContains(self.client.get(detail, {"tab": "journal"}), audit.changes["title"])
        self.assertEqual(b"".join(self.client.get(download).streaming_content), file.read_bytes())
        for user, expected in ((self.stranger, 404), (self.staff, 403), (self.admin, 403)):
            self.client.force_login(user)
            for url, payload in ((edit, self.event_data(self.event.code)), (delete, {}),
                                 (responsible, {"responsible_user": self.staff.pk}), (delete_attachment, {})):
                # The responsible staff member may delete their own evidence.
                if user == self.staff and url == delete_attachment:
                    continue
                with self.subTest(user=user.email, url=url):
                    with self.captureOnCommitCallbacks(execute=True) as callbacks:
                        response = self.client.post(url, payload)
                    self.assertEqual(response.status_code, expected)
                    self.assertEqual(callbacks, [])
                    self.assertEqual(persisted_state(*PLAN_ROWS, *REPORT_ROWS, root=root), before)
        different_event = make_event()
        different_assignment = make_assignee(different_event, self.department)
        self.client.force_login(self.head)
        self.assertEqual(self.client.get(reverse("plan:responsible", args=[
            self.event.pk, different_assignment.pk,
        ])).status_code, 404)

    def test_dsk_event_crud_audit_and_soft_delete(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(reverse("plan:create"), self.event_data()).status_code, 403)
        self.client.force_login(self.dsk)
        self.assertContains(self.client.get(reverse("plan:create")), "Главный исполнитель")
        response = self.client.post(reverse("plan:create"), self.event_data() | {"created_by": self.admin.pk})
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].errors)
        event = Event.objects.get(code="1.8.3")
        self.assertEqual(event.created_by, self.dsk)
        self.assertEqual(event.strategic_plan_id, self.direction.strategic_plan_id)
        self.assertEqual(event.assignees.count(), 2)
        self.assertEqual(event.assignees.filter(is_lead=True).count(), 1)
        self.assertTrue(event.observers.filter(user=self.stranger, added_by=self.dsk).exists())
        edit_url = reverse("plan:edit", args=[event.pk])
        self.assertContains(self.client.get(edit_url), "Изменить мероприятие")
        self.assertRedirects(self.client.post(edit_url, self.event_data() | {
            "deadline": "2026-08-30", "observers": [], "assignments-INITIAL_FORMS": 2,
            "assignments-1-DELETE": "on",
        }), reverse("plan:detail", args=[event.pk]))
        self.assertEqual(event.assignees.count(), 1)
        self.assertFalse(event.observers.exists())
        audit = AuditLog.objects.filter(subject_type="event", subject_id=str(event.pk))
        self.assertTrue(audit.filter(action="deadline_changed").exists())
        self.assertContains(self.client.get(reverse("plan:detail", args=[event.pk]), {"tab": "journal"}), "Изменение срока")
        delete_url = reverse("plan:delete", args=[event.pk])
        self.assertContains(self.client.get(delete_url), "Удалить мероприятие?")
        self.assertTrue(Event.objects.visible_to(self.dsk).filter(pk=event.pk).exists())
        csrf = FormClient(enforce_csrf_checks=True)
        csrf.force_login(self.dsk)
        self.assertEqual(csrf.post(delete_url).status_code, 403)
        response = csrf.get(delete_url)
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, event.title)
        response = csrf.post(delete_url, {"csrfmiddlewaretoken": csrf.cookies["csrftoken"].value}, follow=True)
        self.assertRedirects(response, reverse("plan:index"))
        self.assertContains(response, "Мероприятие удалено.")
        event.refresh_from_db()
        self.assertIsNotNone(event.deleted_at)
        self.assertTrue(audit.filter(action="delete").exists())
        self.assertEqual(self.client.get(reverse("plan:detail", args=[event.pk])).status_code, 404)

    def test_responsible_and_lead_validation(self):
        self.client.force_login(self.dsk)
        url = reverse("plan:create")
        response = self.client.post(url, self.event_data() | {"assignments-0-responsible_user": self.stranger.pk})
        self.assertContains(response, "Выберите сотрудника назначенного департамента.")
        response = self.client.post(url, self.event_data() | {"assignments-1-is_lead": "on"})
        self.assertContains(response, "Укажите ровно одного главного исполнителя.")
        response = self.client.post(url, self.event_data() | {"assignments-0-is_lead": ""})
        self.assertContains(response, "Укажите ровно одного главного исполнителя.")
        response = self.client.post(url, self.event_data() | {
            "assignments-1-official": "", "assignments-1-department": self.department.pk,
        })
        self.assertContains(response, "Уберите повторяющихся исполнителей.")
        self.assertFalse(Event.objects.filter(code="1.8.3").exists())

    def test_head_can_assign_only_own_department(self):
        make_assignee(self.event, self.other, responsible_user=self.stranger)
        another_staff = make_user(department=self.department)
        self.client.force_login(self.head)
        url = reverse("plan:responsible", args=[self.event.pk, self.assignment.pk])
        self.assertContains(self.client.get(url), "Изменить ответственного")
        self.assertContains(self.client.post(url, {"responsible_user": self.stranger.pk}), "Выберите корректный вариант")
        self.assertRedirects(self.client.post(url, {"responsible_user": another_staff.pk}), reverse("plan:detail", args=[self.event.pk]))
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.responsible_user, another_staff)
        other = self.event.assignees.exclude(pk=self.assignment.pk).get()
        self.assertEqual(self.client.post(reverse("plan:responsible", args=[self.event.pk, other.pk])).status_code, 403)

    def test_filters_search_cyrillic_explicit_period_and_executor(self):
        today = timezone.localdate()
        current_half = Half.FIRST if today.month <= 9 else Half.SECOND
        current = make_period(year=today.year, half=current_half)
        old = make_period(year=today.year - 1)
        make_report(self.event, old, execution_status=ExecutionStatus.DONE)
        make_report(self.event, current, execution_status=ExecutionStatus.PARTIAL)
        make_assignee(self.event, self.official)
        self.client.force_login(self.admin)
        index = reverse("plan:index")
        self.assertContains(self.client.get(index, {
            "q": "внешнюю ОЦЕНКУ", "status": ExecutionStatus.PARTIAL, "year": 2026,
            "direction": self.direction.pk, "department": self.department.pk, "executor": self.official.pk,
        }), self.event.title)
        self.assertNotContains(self.client.get(index, {"status": ExecutionStatus.DONE}), self.event.title)
        self.assertContains(self.client.get(index, {"status": ExecutionStatus.DONE, "period": old.pk}), self.event.title)
        unreported = make_event(title="Открыть ресурсный центр")
        response = self.client.get(index, {"period": old.pk})
        self.assertContains(response, self.event.title)
        self.assertNotContains(response, unreported.title)

    def test_cyrillic_search_filters_visible_queryset_in_database(self):
        matching = make_event(title="Учёт успеваемости 100%")
        make_assignee(matching, self.department, responsible_user=self.staff)
        make_event(title=matching.title)
        make_event(title="Учёт успеваемости 1000")
        for query, expected in (("УЧЁТ", [matching]), ("100%", [matching]), ("100_", [])):
            with self.subTest(query=query):
                with self.assertNumQueries(0):
                    rows = search_events(Event.objects.visible_to(self.staff), query)
                self.assertEqual(list(rows.order_by("pk")), expected)

    def test_event_card_escapes_user_supplied_content(self):
        self.event.description = "<script>alert(1)</script>\nСтрока отчёта"
        self.event.save()
        self.client.force_login(self.staff)
        response = self.client.get(reverse("plan:detail", args=[self.event.pk]))
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;<br>Строка отчёта", html=True)
        self.assertNotContains(response, "<script>alert(1)</script>")

    @patch("django.utils.timezone.now", return_value=datetime(2026, 10, 4, 19, tzinfo=UTC))
    def test_event_deadline_filters_and_sort(self, _now):
        monday = date(2026, 10, 5)
        self.assertEqual(timezone.localdate(), monday)
        overdue = make_event(title="Прошедший срок", deadline=monday - timedelta(days=1))
        first = make_event(title="Первый день недели", deadline=monday)
        due = make_event(title="Срок на этой неделе", deadline=monday + timedelta(days=6))
        following = make_event(title="Следующая неделя", deadline=monday + timedelta(days=7))
        self.client.force_login(self.admin)
        index = reverse("plan:index")
        response = self.client.get(index, {"overdue": "on"})
        self.assertIn(overdue, response.context["page"].object_list)
        self.assertNotIn(due, response.context["page"].object_list)
        response = self.client.get(index, {"due_this_week": "on"})
        self.assertNotIn(overdue, response.context["page"].object_list)
        self.assertCountEqual(response.context["page"].object_list, [first, due])
        self.assertNotIn(following, response.context["page"].object_list)
        response = self.client.get(index, {"sort": "-deadline"})
        deadlines = [event.deadline for event in response.context["page"]]
        self.assertEqual(deadlines, sorted(deadlines, reverse=True))

    @patch("django.utils.timezone.now", return_value=datetime(2026, 10, 15, 8, tzinfo=UTC))
    def test_event_overdue_uses_reporting_obligations_when_a_period_applies(self, _now):
        current = make_period(half=Half.SECOND, submission_opens_on=date(2026, 10, 1),
                              submission_deadline=date(2026, 10, 10))
        closed = make_period(closed_at=timezone.now())
        future = make_period(year=2027)
        missing, returned, submitted, unassigned = [make_event() for _ in range(4)]
        for event in (missing, returned, submitted):
            make_assignee(event, self.department)
        make_report(returned, current, state=ReportState.RETURNED, deadline_override=date(2026, 10, 13))
        make_report(submitted, current, state=ReportState.SUBMITTED)
        self.client.force_login(self.dsk)
        url = reverse("plan:index")
        for selected in ({}, {"period": current.pk}):
            page = self.client.get(url, selected | {"overdue": "on"}).context["page"]
            self.assertIn(missing, page.object_list)
            self.assertIn(returned, page.object_list)
            self.assertNotIn(submitted, page.object_list)
            self.assertNotIn(unassigned, page.object_list)
        for period in (closed, future):
            page = self.client.get(url, {"period": period.pk, "overdue": "on"}).context["page"]
            self.assertFalse(page.object_list)

    def test_tasks_group_current_period_report_states_and_show_only_eligible_events(self):
        today = timezone.localdate()
        period = make_period(year=today.year, half=Half.FIRST if today.month <= 9 else Half.SECOND)
        events = [make_event(direction=self.direction) for _ in range(5)]
        for event in events[:4]:
            make_assignee(event, self.department, responsible_user=self.staff)
        make_observer(events[4], self.staff)
        for event, state in zip(events[:3], (ReportState.RETURNED, ReportState.SUBMITTED, ReportState.ACCEPTED), strict=True):
            make_report(event, period, state=state)
        self.client.force_login(self.staff)
        response = self.client.get(reverse("plan:tasks"))
        groups = [[item.event for item in group] for _, group in response.context["groups"]]
        self.assertCountEqual(groups[0], [self.event, events[0], events[3]])
        self.assertEqual(groups[1:], [[events[1]], [events[2]]])
        self.assertContains(response, "Нужно заполнить")
        self.assertNotIn(events[4], groups[0])
        self.client.force_login(self.official)
        self.assertContains(self.client.get(reverse("plan:tasks")), "Мои задачи")


    def test_task_group_pagination_preserves_other_groups_and_period_links(self):
        today = timezone.localdate()
        period = make_period(year=today.year, half=Half.FIRST if today.month <= 9 else Half.SECOND)
        past = make_period(year=today.year - 1)
        make_report(self.event, past, state=ReportState.RETURNED)
        for index in range(26):
            event = make_event(direction=self.direction, created_by=self.dsk, code=f"P{index:02}")
            make_assignee(event, self.department, responsible_user=self.staff)
            make_report(event, period, state=ReportState.SUBMITTED)
            make_report(event, past, state=ReportState.ACCEPTED)
        self.client.force_login(self.staff)
        url = reverse("plan:tasks")
        response = self.client.get(url, {"review_page": 2, "complete_page": 2})
        action, review, complete = [page for _label, page in response.context["groups"]]
        self.assertEqual((action.number, review.number, complete.number), (1, 2, 2))
        self.assertEqual((len(action), len(review), len(complete)), (2, 1, 1))
        self.assertEqual([(task.event, task.period) for task in action], [(self.event, past), (self.event, period)])
        self.assertEqual(review[0].event.code, "P25")
        self.assertEqual(complete[0].event.code, "P25")
        self.assertContains(response, "review_page=1&amp;complete_page=2")
        self.assertContains(response, "review_page=2&amp;complete_page=1")
        self.assertContains(response, f'{reverse("plan:detail", args=[self.event.pk])}?period={past.pk}')

    def test_filtered_list_and_review_links_keep_origin_on_every_card_tab(self):
        self.client.force_login(self.dsk)
        period = make_period(year=2024)
        make_report(self.event, period, state=ReportState.SUBMITTED, submitted_at=timezone.now())
        detail = reverse("plan:detail", args=[self.event.pk])
        for route, filters, fragment in (
            ("plan:index", {"q": "внешнюю оценку", "sort": "-deadline", "page": 1}, ""),
            ("review", {"department": self.department.pk, "page": 1}, "review"),
        ):
            with self.subTest(route=route):
                origin = reverse(route, query=filters | {"direction": self.direction.pk, "period": period.pk})
                entry = reverse("plan:detail", args=[self.event.pk],
                                query={"period": period.pk, "from": origin}, fragment=fragment or None)
                response = self.client.get(origin)
                self.assertContains(response, f'href="{escape(entry)}"')
                response = self.client.get(entry)
                self.assertContains(response, f'class="back-link" href="{escape(origin)}"')
                self.assertContains(response, f'name="from" value="{escape(origin)}"')
                for tab in ("report", "history", "documents", "chat", "journal"):
                    href = reverse("plan:detail", args=[self.event.pk],
                                   query={"tab": tab, "period": period.pk, "from": origin})
                    self.assertContains(response, f'href="{escape(href)}"')
                    result = self.client.get(href)
                    self.assertEqual(result.context["period"], period)
                    self.assertContains(result, f'class="back-link" href="{escape(origin)}"')
                form_url = reverse("plan:reports:return", args=[self.event.pk, period.pk], query={"from": origin})
                self.assertContains(response, f'action="{escape(form_url)}"')
                result = self.client.post(form_url, {"return-comment": ""})
                self.assertContains(result, f'class="back-link" href="{escape(origin)}"')
        result = self.client.get(detail, {"from": "//example.test/", "period": period.pk})
        fallback = reverse("plan:index", query={"period": period.pk})
        self.assertContains(result, f'class="back-link" href="{fallback}"')

    def test_local_decimal_goal_forms_store_comma_and_grouped_input(self):
        self.client.force_login(self.dsk)
        url = reverse("plan:create")
        self.assertContains(self.client.get(url), 'inputmode="decimal"')
        for index, (value, stored) in enumerate((("12,5", "12.50"), ("1 250 000,50", "1250000.50"))):
            with self.subTest(value=value):
                code = f"6.{index}"
                response = self.client.post(url, self.event_data(code) | {
                    "target_type": TargetType.AMOUNT, "target_value": value, "unit": "тг",
                }, follow=True)
                self.assertContains(response, "Мероприятие сохранено.")
                self.assertEqual(Event.objects.get(code=code).target_value, Decimal(stored))

    @patch("django.utils.timezone.now", return_value=datetime(2026, 12, 31, 19, tzinfo=UTC))
    def test_event_deadlines_explain_urgency_and_long_text_can_wrap(self, _now):
        self.client.force_login(self.dsk)
        today = timezone.localdate()
        for days, label in ((-1, "Просрочено"), (0, "Сегодня"), (4, "через 4 дня")):
            self.event.deadline = today + timedelta(days=days)
            self.event.title = "М" * 200
            self.event.description = "О" * 300
            self.event.save()
            response = self.client.get(reverse("plan:detail", args=[self.event.pk]))
            self.assertContains(response, f"{self.event.deadline:%d.%m.%Y} · {label}")
            self.assertContains(response, f'<h1 class="wrap-anywhere">{self.event.title}</h1>')
            self.assertContains(response, f'<p class="wrap-anywhere">{self.event.description}</p>')
            self.assertContains(response, '<div class="min-w-0"><div class="actions">')

    @patch("django.utils.timezone.now", return_value=datetime(2026, 9, 30, 19, tzinfo=UTC))
    def test_event_and_relationship_changes_record_exact_audit_context(self, now):
        self.client.force_login(self.dsk)
        data = self.event_data()
        self.assertEqual(self.client.post(reverse("plan:create"), data, **AUDIT_REQUEST).status_code, 302)
        event = Event.objects.get(code=data["code"])
        create_fields = {field: data[field] for field in ("code", "title", "direction", "target_type", "unit",
                                                           "target_year", "deadline")}
        assert_audit(self, self.dsk, event, AuditAction.CREATE, {
            field: {"before": None, "after": value}
            for field, value in (create_fields | {"description": "", "target_value": "75.00"}).items()
        }, now())
        dept_type, user_type = assignment_types()
        department = {"assignable_type_id": dept_type.pk, "assignable_id": self.department.pk,
                      "is_lead": True, "responsible_user_id": self.staff.pk}
        official = {"assignable_type_id": user_type.pk, "assignable_id": self.official.pk,
                    "is_lead": False, "responsible_user_id": None}
        assignments = sorted((department, official), key=lambda value: value["assignable_type_id"])
        assert_audit(self, self.dsk, event, AuditAction.ASSIGNEES_CHANGED,
                     {"assignments": {"before": [], "after": assignments}}, now())
        assert_audit(self, self.dsk, event, AuditAction.OBSERVERS_CHANGED,
                     {"observers": {"before": [], "after": [self.stranger.pk]}}, now())
        previous_pk = AuditLog.objects.latest("pk").pk
        response = self.client.post(reverse("plan:edit", args=[event.pk]), data | {
            "title": "Изменение названия", "observers": [], "assignments-INITIAL_FORMS": 2,
            "assignments-1-DELETE": "on",
        }, **AUDIT_REQUEST)
        self.assertEqual(response.status_code, 302)
        event.refresh_from_db()
        self.assertEqual(event.title, "Изменение названия")
        assert_audit(self, self.dsk, event, AuditAction.UPDATE,
                     {"title": {"before": data["title"], "after": event.title}}, now(), previous_pk=previous_pk)
        assert_audit(self, self.dsk, event, AuditAction.ASSIGNEES_CHANGED,
                     {"assignments": {"before": assignments, "after": [department]}}, now(), previous_pk=previous_pk)
        assert_audit(self, self.dsk, event, AuditAction.OBSERVERS_CHANGED,
                     {"observers": {"before": [self.stranger.pk], "after": []}}, now(), previous_pk=previous_pk)
