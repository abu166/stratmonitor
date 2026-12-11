from datetime import timedelta
from html import escape

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.core.enums import ReportState, Role
from apps.core.tests.factories import (
    make_assignee, make_current_period, make_department, make_event, make_report, make_user,
)
from apps.core.tests.form_client import FormClient


class DepartmentJourneyTests(TestCase):
    client_class = FormClient

    def test_head_can_reassign_an_overdue_report_from_department_drilldown(self):
        department = make_department()
        head = make_user(role=Role.DEPT_HEAD, department=department)
        old, new = (make_user(department=department) for _ in range(2))
        event = make_event()
        assignment = make_assignee(event, department, responsible_user=old)
        today = timezone.localdate()
        period = make_current_period(submission_deadline=today - timedelta(days=1))
        self.client.force_login(head)
        home = self.client.get(reverse("home"), {"period": period.pk, "plan_year": 2026})
        _, stats, overdue_link = home.context["department_rows"][0]
        self.assertEqual(stats.timing.overdue, 1)
        self.assertContains(home, f'href="{escape(overdue_link)}"')
        overdue = self.client.get(overdue_link)
        self.assertContains(overdue, "Ответственный за отчёт")
        self.assertContains(overdue, old.get_full_name())
        action = reverse("plan:responsible", args=[event.pk, assignment.pk], query={
            "from": overdue_link, "period": period.pk,
        })
        self.assertContains(overdue, f'href="{escape(action)}"')
        self.assertContains(overdue, "Изменить ответственного")
        response = self.client.post(action, {"responsible_user": new.pk}, follow=True)
        self.assertRedirects(response, overdue_link)
        self.assertContains(response, f"Ответственный за отчёт — {new.get_full_name()}.")
        assignment.refresh_from_db()
        self.assertEqual(assignment.responsible_user_id, new.pk)

    def test_tasks_distinguish_completed_submissions_from_open_overdue_reports(self):
        department = make_department()
        staff = make_user(department=department)
        today = timezone.localdate()
        period = make_current_period(submission_deadline=today - timedelta(days=1))
        for label in ("Вовремя", "Поздно", "Ожидает отправки"):
            event = make_event(title=label)
            make_assignee(event, department, responsible_user=staff)
            if label != "Ожидает отправки":
                make_report(event, period, state=ReportState.ACCEPTED, submitted_at=timezone.now(),
                            submitted_deadline=today if label == "Вовремя" else today - timedelta(days=1))
        self.client.force_login(staff)
        response = self.client.get(reverse("plan:tasks"))
        for label in ("Срок мероприятия", "Сдать отчёт до", "Сдан в срок", "Сдан с опозданием", "Просрочено"):
            self.assertContains(response, label)
        self.assertContains(response, "Просрочено", count=1)
