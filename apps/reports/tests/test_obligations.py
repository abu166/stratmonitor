from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.analytics.queries import DashboardQuery
from apps.calendar_app.queries import calendar_entries
from apps.core.enums import ExecutionStatus, Half, ReportState, Role
from apps.core.tests.factories import make_assignee, make_event, make_observer, make_period, make_report, make_user
from apps.notifications.scheduled import DeadlineLadder, DigestBuilder
from apps.reports.models import EventReport
from apps.reports.obligations import outstanding_obligations


class ObligationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.official = make_user(role=Role.OFFICIAL)
        cls.dsk = make_user(role=Role.DSK)
        cls.first = make_period(submission_deadline=date(2026, 9, 30))
        cls.second = make_period(half=Half.SECOND, submission_opens_on=date(2026, 10, 1),
                                 submission_deadline=date(2026, 10, 8))
        cls.event = make_event(title="Обязательство без черновика", deadline=date(2026, 11, 30))
        make_assignee(cls.event, cls.official)

    def test_ladder_creates_missing_report_only_when_a_reminder_is_due(self):
        ladder = DeadlineLadder(date(2026, 9, 23))
        DeadlineLadder(date(2026, 9, 22)).run()
        self.assertFalse(EventReport.objects.exists())
        with self.captureOnCommitCallbacks(execute=True):
            ladder.run()
            ladder.run()
        report = self.event.reports.get()
        self.assertEqual((report.reporting_period_id, report.state), (self.first.pk, ReportState.DRAFT))
        self.assertEqual(self.official.notificationlog_set.get().kind, "d-7")
        self.assertEqual(self.official.notifications.filter(kind="DeadlineReminder").count(), 1)

    def test_digest_includes_missing_next_period_within_14_days(self):
        limit = date(2026, 10, 8)
        today = limit - timedelta(days=14)
        third = make_period(year=2027, submission_opens_on=limit + timedelta(days=1),
                            submission_deadline=limit + timedelta(days=1))
        observed = make_event()
        make_observer(observed, self.official)
        make_assignee(observed, make_user(role=Role.OFFICIAL, is_active=True))
        items = dict(DigestBuilder(today).items())[self.official]
        self.assertEqual([(event.pk, period.pk) for _, event, period in items],
                         [(self.event.pk, self.first.pk), (self.event.pk, self.second.pk)])
        self.assertNotIn(third, [period for _, _, period in items])
        self.assertFalse(EventReport.objects.exists())

    def test_overdue_kpi_and_urgent_list_share_the_same_outstanding_pairs(self):
        timestamp = datetime(2026, 9, 28, 6, tzinfo=UTC)
        due = date(2026, 9, 30)
        other_events = {}
        for state in ReportState:
            event = other_events[state] = make_event()
            make_assignee(event, self.official)
            make_report(event, self.first, state=state, execution_status=(
                ExecutionStatus.DONE if state == ReportState.ACCEPTED else None
            ), submitted_at=timestamp if state in (ReportState.DRAFT, ReportState.RETURNED) else None)
        unassigned = make_event()
        today = due + timedelta(days=1)
        default = DashboardQuery(self.dsk, {}, today=today).run()
        selected = DashboardQuery(self.dsk, {"period": self.second}, today=today).run()
        for key in ("assigned", "reviewing"):
            self.assertEqual(getattr(default["summary"], key), getattr(selected["summary"], key))
        self.assertEqual(default["summary"].execution.counts, selected["summary"].execution.counts)
        previous = DashboardQuery(self.dsk, {"period": self.first}, today=today).run()
        self.assertEqual(previous["summary"].timing.overdue, 3)
        self.assertCountEqual([event for event, _, _ in previous["urgent"]],
                              [self.event, other_events[ReportState.DRAFT], other_events[ReportState.RETURNED]])
        self.assertNotIn(unassigned, [event for event, _, _ in previous["urgent"]])

    def test_tasks_link_to_each_open_period_and_exclude_closed_or_unopened_future_periods(self):
        make_report(self.event, self.first, state=ReportState.RETURNED)
        make_period(year=2027)
        self.client.force_login(self.official)
        with patch("apps.reports.deadlines.DeadlineResolver.local_date", return_value=date(2026, 10, 1)):
            response = self.client.get(reverse("plan:tasks"))
            action = response.context["groups"][0][1]
            self.assertEqual({(item.event.pk, item.period.pk) for item in action},
                             {(self.event.pk, self.first.pk), (self.event.pk, self.second.pk)})
            for period in (self.first, self.second):
                self.assertContains(response, reverse("plan:detail", args=[self.event.pk], query={"period": period.pk}))
            self.first.closed_at = datetime(2026, 10, 1, tzinfo=UTC)
            self.first.save(update_fields=["closed_at"])
            self.assertEqual([item.period.pk for item in outstanding_obligations(user=self.official)], [self.second.pk])

    def test_calendar_shows_first_report_deadline_and_events_filter_on_selected_period(self):
        with patch("apps.reports.deadlines.DeadlineResolver.local_date", return_value=date(2026, 10, 5)):
            entries = calendar_entries(self.official, date(2026, 10, 1), date(2026, 10, 31))
        due = self.second.submission_deadline
        self.assertIn(reverse("plan:detail", args=[self.event.pk], query={"period": self.second.pk}),
                      [entry["url"] for entry in entries[due]])
        self.assertFalse(EventReport.objects.exists())

        self.client.force_login(self.official)
        index = reverse("plan:index")
        with patch("apps.plan.queries.timezone.localdate", return_value=date(2026, 10, 5)):
            response = self.client.get(index, {"period": self.second.pk, "due_this_week": "on"})
            self.assertContains(response, self.event.title)
            response = self.client.get(index, {"period": self.first.pk, "overdue": "on"})
            self.assertContains(response, self.event.title)
            make_report(self.event, self.first, deadline_override=date(2026, 10, 16))
            response = self.client.get(index, {"period": self.first.pk, "overdue": "on"})
            self.assertNotContains(response, self.event.title)
