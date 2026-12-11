from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from html import escape
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.analytics.metrics import UNASSESSED, ExecutionIndex, Timeliness
from apps.analytics.progress import ProgressCalculator
from apps.analytics.queries import DashboardQuery
from apps.core.enums import ExecutionStatus, Half, ReportState, Role, TargetType
from apps.core.tests.factories import (
    make_assignee, make_department, make_direction, make_event, make_period, make_plan, make_report, make_user,
)


class CalculatorTests(SimpleTestCase):
    def test_progress_numeric_and_binary(self):
        from apps.plan.models import Event
        from apps.reports.models import EventReport

        event = Event(target_type=TargetType.PERCENT, target_value=Decimal("100"))
        report = EventReport(actual_value=Decimal("25"))
        self.assertEqual(ProgressCalculator.ratio(event, report), Decimal("0.25"))
        report.actual_value = Decimal("130")
        self.assertEqual(ProgressCalculator.ratio(event, report), 1)
        for target in (None, Decimal("0")):
            event.target_value = target
            self.assertIsNone(ProgressCalculator.ratio(event, report))
        event.target_type = TargetType.BINARY
        for actual, expected in ((True, 1), (False, 0), (None, 0)):
            report.actual_binary = actual
            self.assertEqual(ProgressCalculator.ratio(event, report), expected)

    def test_index_and_done_percent_have_assessed_denominator(self):
        from apps.reports.models import EventReport

        done = EventReport(execution_status=ExecutionStatus.DONE)
        partial = EventReport(execution_status=ExecutionStatus.PARTIAL)
        failed = EventReport(execution_status=ExecutionStatus.NOT_DONE)
        empty = EventReport()
        complete = ExecutionIndex([done, partial, failed, empty])
        self.assertEqual(complete.index, 50)
        self.assertEqual(complete.done_percent, Decimal("33.3"))
        self.assertEqual(complete.counts[UNASSESSED], 1)
        self.assertEqual(ExecutionIndex([done, failed, empty]).index, 50)
        self.assertIsNone(ExecutionIndex([empty]).index)
        self.assertIsNone(ExecutionIndex([]).done_percent)


class DashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.today = date(2026, 9, 24)
        cls.period = make_period(submission_deadline=cls.today + timedelta(days=3))
        cls.period2 = make_period(half=Half.SECOND)
        cls.dept1 = make_department(short_name="Аналитика")
        cls.dept2 = make_department(short_name="Инфраструктура")
        cls.dsk = make_user(role=Role.DSK)
        cls.staff = make_user(department=cls.dept1)
        cls.direction = make_direction()
        direction2 = make_direction(strategic_plan=cls.direction.strategic_plan, number=2)
        cls.done = make_event(direction=cls.direction, title="Совместная задача")
        cls.partial = make_event(direction=cls.direction)
        cls.missing = make_event(direction=cls.direction)
        cls.in_review = make_event(direction=direction2, title="Чужой отчёт")
        cls.overdue = make_event(direction=direction2, title="Чужой долг")
        for event in (cls.done, cls.partial, cls.missing):
            make_assignee(event, cls.dept1)
        for event in (cls.done, cls.in_review, cls.overdue):
            make_assignee(event, cls.dept2)
        # 18:59Z is 23:59 locally; 19:00Z is already the next day.
        boundary = datetime(2026, 9, 22, 19, tzinfo=UTC)
        for event, status, time in (
            (cls.done, ExecutionStatus.DONE, boundary - timedelta(minutes=1)),
            (cls.partial, ExecutionStatus.PARTIAL, boundary + timedelta(days=1)),
        ):
            make_report(event, cls.period, execution_status=status, submitted_at=time,
                        deadline_override=date(2026, 9, 22), state=ReportState.ACCEPTED)
        make_report(cls.in_review, cls.period, state=ReportState.SUBMITTED,
                    submitted_at=datetime(2026, 9, 23, 8, tzinfo=UTC))
        make_report(cls.overdue, cls.period, deadline_override=date(2026, 9, 20))
        make_report(cls.done, cls.period2, execution_status=ExecutionStatus.NOT_DONE)
        deleted = make_event(direction=cls.direction, deleted_at=timezone.now())
        make_report(deleted, cls.period, execution_status=ExecutionStatus.NOT_DONE)

    def test_timeliness_uses_local_inclusive_deadline_and_only_late_delays(self):
        from apps.reports.models import EventReport

        reports = EventReport.objects.filter(reporting_period=self.period,
                                             event__in=[self.done, self.partial, self.overdue])
        stats = Timeliness(reports.select_related("reporting_period"), self.today)
        self.assertEqual((stats.on_time, stats.average_delay, stats.overdue), (50, 2, 1))

    def test_dashboard_metrics_department_overlap_and_chart_links(self):
        self.client.force_login(self.dsk)
        with patch("apps.reports.deadlines.DeadlineResolver.local_date", wraps=timezone.localdate) as local_date:
            local_date.side_effect = lambda timestamp=None: self.today if timestamp is None else timezone.localdate(timestamp)
            response = self.client.get(reverse("home"))
        self.assertContains(response, "Горящие сроки")
        self.assertContains(response, "75 %")
        self.assertContains(response, "<td>75</td>", html=True)
        summary = response.context["summary"]
        self.assertEqual((summary.assigned, summary.execution.index, summary.execution.done_percent), (5, 75, 50))
        self.assertEqual((summary.reviewing, summary.timing.overdue), (1, 1))
        self.assertEqual(summary.execution.counts[UNASSESSED], 2)
        self.assertEqual((summary.saved_reports, summary.missing_reports), (4, 1))
        departments = response.context["departments"]
        self.assertEqual([(dept.pk, row.assigned, row.execution.done) for dept, row in departments],
                         [(self.dept2.pk, 3, 1), (self.dept1.pk, 3, 1)])
        self.assertContains(response, '<th scope="col">Сохранённых отчётов</th>', html=True)
        self.assertContains(response, '<th scope="col">Отчёты не созданы</th>', html=True)
        self.assertContains(response, '<th scope="col">ЧАСТИЧНО ИСПОЛНЕНО</th>', html=True)
        for _, department in departments:
            events, saved, missing, *statuses = department.execution_values()[:-1]
            self.assertEqual((events, saved + missing), (3, 3))
            self.assertEqual(saved, sum(statuses))
        self.assertEqual([event.pk for event, _, _ in response.context["urgent"]], [self.overdue.pk, self.missing.pk])
        self.assertEqual([value for _, value in response.context["periods"]], [75, 0])
        self.assertIn("status=done", response.context["charts"]["statuses"][0]["url"])

    def test_urgent_links_to_the_previous_period_while_its_window_is_open(self):
        self.period.submission_deadline = date(2026, 10, 10)
        self.period.save(update_fields=["submission_deadline"])
        second = self.period2
        self.client.force_login(self.dsk)
        with patch("apps.reports.deadlines.DeadlineResolver.local_date", return_value=date(2026, 10, 3)):
            response = self.client.get(reverse("home"))
        self.assertEqual(response.context["active_period"], second)
        self.assertIn((self.missing, date(2026, 10, 10), self.period), response.context["urgent"])
        self.assertContains(response, f'{reverse("plan:detail", args=[self.missing.pk])}?period={self.period.pk}')

    def test_default_overdue_kpi_counts_the_same_open_windows_as_urgent_deadlines(self):
        self.period.submission_deadline = date(2026, 10, 2)
        self.period.save(update_fields=["submission_deadline"])
        self.period2.submission_deadline = date(2026, 12, 31)
        self.period2.save(update_fields=["submission_deadline"])
        self.client.force_login(self.dsk)
        with patch("apps.reports.deadlines.DeadlineResolver.local_date", return_value=date(2026, 10, 10)):
            dashboard = self.client.get(reverse("home"))
            explicit = self.client.get(reverse("home"), {"period": self.period2.pk})
        overdue = [item for item in dashboard.context["urgent"] if item[1] < date(2026, 10, 10)]
        self.assertGreater(len(overdue), 0)
        self.assertEqual(dashboard.context["summary"].timing.overdue, len(overdue))
        self.assertEqual(explicit.context["summary"].timing.overdue, 0)

    def test_direction_drilldown_includes_events_without_reports(self):
        for user in (make_user(role=Role.LEADERSHIP), self.staff):
            self.client.force_login(user)
            response = self.client.get(reverse("home"), {"period": self.period.pk})
            for (direction, summary), chart in zip(response.context["directions"], response.context["charts"]["directions"], strict=True):
                with self.subTest(role=user.role, direction=direction):
                    page = self.client.get(chart["url"])
                    self.assertEqual(page.context["period"], self.period)
                    self.assertEqual(page.context["page"].paginator.count, summary.assigned)
            if user.role == Role.STAFF:
                self.assertContains(response, 'data-responsive-filters')
                self.assertContains(response, 'href="/events/tasks/"')
                self.assertIsNotNone(response.context["my_tasks"])
        self.assertContains(response, "Как рассчитаны показатели")

    def test_staff_dashboard_and_event_drilldown_are_scoped(self):
        self.client.force_login(self.staff)
        filters = {"year": 2026, "period": self.period.pk, "direction": self.direction.pk,
                   "department": self.dept1.pk, "status": ExecutionStatus.DONE}
        response = self.client.get(reverse("home"), filters)
        self.assertContains(response, "dashboard-data")
        self.assertNotContains(response, self.overdue.title)
        self.assertNotContains(response, self.in_review.title)
        self.assertEqual(response.context["summary"].assigned, 1)
        target = response.context["charts"]["directions"][0]["urls"][ExecutionStatus.DONE]
        events = self.client.get(target)
        self.assertContains(events, self.done.title)
        self.assertNotContains(events, self.in_review.title)
        result = DashboardQuery(self.staff, {}, today=self.today).run()
        self.assertEqual(result["summary"].assigned, 3)
        self.assertEqual(result["summary"].reviewing, 0)

    def test_department_ranking_uses_unrounded_execution_ratio(self):
        lower, higher = make_department(short_name="Первый"), make_department(short_name="Второй")
        for department, count, done, partial, day in ((lower, 23, 8, 1, 26), (higher, 27, 10, 0, 28)):
            statuses = [ExecutionStatus.DONE] * done + [ExecutionStatus.PARTIAL] * partial
            statuses.extend([ExecutionStatus.NOT_DONE] * (count - len(statuses)))
            for status in statuses:
                event = make_event(direction=self.direction, created_by=self.dsk)
                make_assignee(event, department)
                make_report(event, self.period, state=ReportState.ACCEPTED, execution_status=status,
                            submitted_at=datetime(2026, 9, day, 6, tzinfo=UTC))
        ranking = DashboardQuery(self.dsk, {}, today=self.today).run()["departments"]
        rating = [(department, summary) for department, summary in ranking if department in {lower, higher}]
        self.assertEqual([summary.execution.index for _, summary in rating], [37, 37])
        self.assertEqual([summary.timing.on_time for _, summary in rating], [0, 100])
        self.assertEqual([department for department, _ in rating], [higher, lower])


    def test_plan_year_filters_plan_range_and_survives_every_chart_drilldown(self):
        other_plan = make_plan(year_from=2026, year_to=2028)
        other = make_event(direction=make_direction(strategic_plan=other_plan), target_year=2026,
                           title="Мероприятие другого плана")
        make_assignee(other, self.dept1)
        make_report(other, self.period, execution_status=ExecutionStatus.DONE)
        self.client.force_login(self.dsk)
        params = {"plan_year": 2025, "year": 2026, "period": self.period.pk}
        response = self.client.get(reverse("home"), params)
        self.assertContains(response, "Год плана")
        self.assertContains(response, "Целевой год")
        self.assertEqual(response.context["summary"].assigned, 5)
        charts = response.context["charts"]
        for group in ("statuses", "departments", "periods", "directions"):
            self.assertTrue(charts[group])
            for item in charts[group]:
                for url in item["urls"].values() if group == "directions" else [item["url"]]:
                    filters = parse_qs(urlparse(url).query)
                    self.assertEqual((filters["plan_year"], filters["year"]), (["2025"], ["2026"]))
        drilldown = self.client.get(charts["statuses"][0]["url"])
        self.assertContains(drilldown, self.done.title)
        self.assertNotContains(drilldown, other.title)
        self.assertEqual(self.client.get(reverse("home"), params | {"plan_year": 2029})
                         .context["summary"].assigned, 5)
        self.assertEqual(self.client.get(reverse("home"), params | {"year": 2025})
                         .context["summary"].assigned, 0)

    def test_dashboard_renders_keyed_status_and_keyboard_links_for_all_charts(self):
        self.client.force_login(self.dsk)
        response = self.client.get(reverse("home"), {"period": self.period.pk, "plan_year": 2026})
        query = {"plan_year": 2026, "period": self.period.pk, "dashboard_scope": "on"}
        for chart, extra in (
            ("status", {"status": ExecutionStatus.DONE}),
            ("direction", {"direction": self.direction.pk, "status": ExecutionStatus.PARTIAL}),
            ("department", {"department": self.dept1.pk}),
            ("period", {}),
        ):
            with self.subTest(chart=chart):
                self.assertContains(response, f'id="chart-{chart}" role="img" aria-labelledby="{chart}-title"')
                href = reverse("plan:index", query=query | extra)
                section = response.content.decode().split(f'aria-labelledby="{chart}-title">', 1)[1].split("</section>", 1)[0]
                self.assertIn(f'href="{escape(href)}"', section)
                self.assertContains(self.client.get(href), "Мероприятия")
        self.assertContains(response, 'class="direction-dot" style="background-color:#059669" aria-hidden="true"')

    def test_dashboard_timeline_shows_an_empty_state_when_no_report_is_assessed(self):
        unassessed = make_period(year=self.period.year + 1)
        make_report(self.done, unassessed)
        self.client.force_login(self.dsk)
        response = self.client.get(reverse("home"), {"period": unassessed.pk})
        self.assertContains(response, "Нет оценённых отчётов за выбранные периоды.")
        self.assertNotContains(response, 'id="chart-period"')
        self.assertContains(response, str(unassessed))

    def test_dashboard_json_script_round_trips_hostile_chart_labels(self):
        import json
        import re

        from django.core.serializers.json import DjangoJSONEncoder

        self.client.force_login(self.dsk)
        hostile = '</script><img src=x onerror="alert(1)">&'
        self.direction.title = hostile
        self.direction.save(update_fields=["title"])
        page = self.client.get(reverse("home"), {"period": self.period.pk})
        self.assertNotContains(page, hostile)
        encoded, = re.findall(r'<script id="dashboard-data" type="application/json">(.*?)</script>',
                             page.content.decode(), flags=re.DOTALL)
        data = json.loads(encoded)
        self.assertEqual(data, json.loads(json.dumps(page.context["charts"], cls=DjangoJSONEncoder)))
        self.assertIn(f"1. {hostile}", [item["label"] for item in data["directions"]])
        self.assertNotIn("<", encoded)
        self.assertNotIn("&", encoded)
