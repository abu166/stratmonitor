from datetime import date

from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Department, User
from apps.audit.models import AuditLog
from apps.contacts.models import ImportantContact
from apps.core.enums import AuditAction, ExecutionStatus, Half, ReportState, Role
from apps.core.tests.factories import (
    make_assignee, make_audit, make_contact, make_department, make_event, make_notification, make_period, make_user,
)
from apps.reports.models import ReportingPeriod


class AdministrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user(role=Role.ADMIN)
        cls.dsk = make_user(role=Role.DSK)

    def test_department_and_contact_management(self):
        self.client.force_login(self.admin)
        data = {"name": "Департамент развития кампуса", "short_name": "Кампус", "is_active": "on"}
        self.assertContains(self.client.get(reverse("adminpanel:departments_create")), "Краткое название")
        self.assertRedirects(self.client.post(reverse("adminpanel:departments_create"), data), reverse("adminpanel:departments"))
        department = Department.objects.get(name=data["name"])
        self.assertContains(self.client.get(reverse("adminpanel:departments")), department.name)
        edit_url = reverse("adminpanel:departments_edit", args=[department.pk])
        self.assertContains(self.client.get(edit_url), department.name)
        self.assertRedirects(self.client.post(edit_url, data | {"room": "507"}), reverse("adminpanel:departments"))
        department.refresh_from_db()
        self.assertEqual(department.room, "507")
        delete_url = reverse("adminpanel:departments_delete", args=[department.pk])
        self.assertContains(self.client.get(delete_url), department.name)
        self.assertRedirects(self.client.post(delete_url), reverse("adminpanel:departments"))
        self.assertFalse(Department.objects.filter(pk=department.pk).exists())

        self.client.force_login(self.dsk)
        self.assertEqual(self.client.get(reverse("adminpanel:departments")).status_code, 403)
        contact_data = {"title": "Служба охраны", "phone": "+7 7172 33 22 11", "note": "Круглосуточно", "sort": 2}
        self.assertContains(self.client.get(reverse("adminpanel:contacts_create")), "Телефон")
        self.assertRedirects(self.client.post(reverse("adminpanel:contacts_create"), contact_data), reverse("adminpanel:contacts"))
        contact = ImportantContact.objects.get(title=contact_data["title"])
        self.assertContains(self.client.get(reverse("adminpanel:contacts")), contact.title)
        self.assertContains(self.client.get(reverse("contacts")), contact.phone)
        edit_url = reverse("adminpanel:contacts_edit", args=[contact.pk])
        self.assertContains(self.client.get(edit_url), contact.title)
        self.assertRedirects(self.client.post(edit_url, contact_data | {"phone": "1100"}), reverse("adminpanel:contacts"))
        delete_url = reverse("adminpanel:contacts_delete", args=[contact.pk])
        self.assertContains(self.client.get(delete_url), contact.title)
        self.assertRedirects(self.client.post(delete_url), reverse("adminpanel:contacts"))

    def test_period_crud_closing_and_reopening_for_both_roles(self):
        self.client.force_login(self.dsk)
        data = {"year": 2027, "half": Half.SECOND, "submission_opens_on": "2027-12-01", "submission_deadline": "2027-12-31"}
        self.assertContains(self.client.get(reverse("adminpanel:periods_create")), "Крайний срок приёма")
        self.assertRedirects(self.client.post(reverse("adminpanel:periods_create"), data), reverse("adminpanel:periods"))
        period = ReportingPeriod.objects.get()
        self.assertEqual((period.starts_on, period.ends_on), (date(2027, 10, 1), date(2027, 12, 31)))
        self.assertContains(self.client.get(reverse("adminpanel:periods")), "31.12.2027")
        self.assertContains(self.client.get(reverse("adminpanel:periods_edit", args=[period.pk])), "31")
        self.assertRedirects(self.client.post(reverse("adminpanel:periods_edit", args=[period.pk]),
                                             data | {"submission_deadline": "2028-01-05"}), reverse("adminpanel:periods"))
        close = reverse("adminpanel:close_period", args=[period.pk])
        self.assertEqual(self.client.get(close).status_code, 405)
        self.assertRedirects(self.client.post(close), reverse("adminpanel:periods"))
        period.refresh_from_db()
        self.assertIsNotNone(period.closed_at)
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.post(reverse("adminpanel:reopen_period", args=[period.pk])), reverse("adminpanel:periods"))
        period.refresh_from_db()
        self.assertIsNone(period.closed_at)
        self.assertTrue(AuditLog.objects.filter(user=self.dsk, action=AuditAction.PERIOD_CLOSED).exists())
        self.assertTrue(AuditLog.objects.filter(user=self.admin, action=AuditAction.PERIOD_REOPENED).exists())
        delete = reverse("adminpanel:periods_delete", args=[period.pk])
        self.assertContains(self.client.get(delete), "Отчётный период")
        self.assertRedirects(self.client.post(delete), reverse("adminpanel:periods"))

    def test_admin_updates_roles_and_active_state_and_can_delete_unreferenced_user(self):
        user = make_user()
        self.client.force_login(self.admin)
        data = {
            "email": user.email, "first_name": "Мария", "last_name": "Иванова", "role": Role.LEADERSHIP,
            "position": "Руководитель аппарата", "phone_internal": "331",
        }
        edit = reverse("adminpanel:users_edit", args=[user.pk])
        self.assertContains(self.client.get(edit), "Установить пароль")
        self.assertRedirects(self.client.post(edit, data), reverse("adminpanel:users"))
        user.refresh_from_db()
        self.assertEqual(user.role, Role.LEADERSHIP)
        self.assertEqual(user.phone_internal, "331")
        self.assertFalse(user.is_active)
        self.assertTrue(AuditLog.objects.filter(action=AuditAction.ROLE_CHANGED, subject_id=str(user.pk)).exists())
        delete = reverse("adminpanel:users_delete", args=[user.pk])
        self.assertContains(self.client.get(delete), "Удалить эту запись?")
        self.assertRedirects(self.client.post(delete), reverse("adminpanel:users"))
        self.assertFalse(User.objects.filter(pk=user.pk).exists())

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_password_resend_throttled_and_post_only(self):
        cache.clear()
        self.client.force_login(self.admin)
        user = make_user()
        url = reverse("adminpanel:password_link", args=[user.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        with self.captureOnCommitCallbacks(execute=True):
            for _ in range(5):
                self.assertEqual(self.client.post(url).status_code, 302)
        self.assertEqual(self.client.post(url).status_code, 429)
        self.assertEqual(len(mail.outbox), 5)

    def test_admin_must_reassign_responsible_staff_before_deleting_account(self):
        department = make_department()
        user = make_user(department=department)
        assignment = make_assignee(make_event(), department, responsible_user=user)
        self.client.force_login(self.admin)
        delete = reverse("adminpanel:users_delete", args=[user.pk])
        self.assertContains(self.client.post(delete), "переназначьте")
        assignment.refresh_from_db()
        self.assertEqual(assignment.responsible_user_id, user.pk)
        self.assertTrue(User.objects.filter(pk=user.pk).exists())
        self.assertFalse(AuditLog.objects.filter(action=AuditAction.DELETE, subject_id=str(user.pk)).exists())

    def test_audit_view_filters_paginates_and_refuses_writes(self):
        url = reverse("adminpanel:audit")
        entry = make_audit(user=self.admin, action=AuditAction.UPDATE, subject_id="101")
        for pk in range(26):
            make_audit(user=self.dsk, action=AuditAction.CREATE, subject_id=str(pk))
        for user in (self.admin, self.dsk):
            self.client.force_login(user)
            response = self.client.get(url)
            self.assertTrue(response.context["page"].has_next())
            self.assertContains(response, "Страница 1 из 2")
            response = self.client.get(url, {"user": self.admin.pk, "action": AuditAction.UPDATE,
                                            "date_from": timezone.localdate().isoformat()})
            self.assertEqual(list(response.context["page"]), [entry])
            self.assertEqual(self.client.post(url, {"action": "delete"}).status_code, 405)

    def test_role_navigation_and_notification_count(self):
        make_notification(self.admin)
        make_notification(self.admin, read_at=timezone.now())
        make_notification(self.dsk)
        make_contact()
        self.client.force_login(self.admin)
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Администрирование")
        self.assertNotContains(response, "Проверка")
        self.assertEqual(response.context["notification_unread_count"], 1)
        self.assertContains(self.client.get(reverse("contacts")), "Служба безопасности кампуса")
        self.client.force_login(self.dsk)
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Периоды")
        self.assertContains(response, "Проверка")
        self.assertNotContains(response, "Администрирование")
        self.assertContains(self.client.get(reverse("calendar")), "Добавить личное событие")
        self.assertContains(self.client.get(reverse("review")), "Нет отчётов на проверке.")
        self.assertContains(self.client.get(reverse("exports")), "Запросить выгрузку")
        self.assertContains(self.client.get(reverse("imports")), "Файл Excel или Word")

    def test_period_deadline_edit_validates_overrides_and_notifies_only_affected_editors(self):
        from django.core.exceptions import ValidationError

        from apps.core.tests.factories import make_period, make_report
        from apps.notifications.models import Notification

        period = make_period()
        department = make_department()
        head = make_user(role=Role.DEPT_HEAD, department=department)
        staff = make_user(department=department)
        missing, standard, overridden = (make_event() for _ in range(3))
        for event in (missing, standard, overridden):
            make_assignee(event, department, responsible_user=staff)
        make_report(standard, period)
        make_report(overridden, period, deadline_override=date(2026, 9, 12))

        self.client.force_login(self.dsk)
        edit = reverse("adminpanel:periods_edit", args=[period.pk])
        data = {"year": period.year, "half": period.half, "submission_deadline": "2026-10-03"}
        response = self.client.post(edit, data | {"submission_opens_on": "2026-09-13"})
        self.assertContains(response, "Начало приёма позже индивидуального срока")
        period.refresh_from_db()
        self.assertEqual(period.submission_deadline, date(2026, 9, 30))
        period.submission_opens_on = date(2026, 9, 13)
        with self.assertRaises(ValidationError):
            period.save(update_fields=["submission_opens_on"])
        self.assertFalse(Notification.objects.exists())

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(edit, data | {"submission_opens_on": "2026-09-12"})
        self.assertRedirects(response, reverse("adminpanel:periods"))
        self.assertCountEqual(Notification.objects.filter(kind="DeadlineChanged").values_list("event_id", "user_id"),
                              [(event.pk, user.pk) for event in (missing, standard) for user in (head, staff)])
        self.assertFalse(missing.reports.exists())

    def test_resource_deletions_show_confirmation_and_flash_after_csrf_post(self):
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        for resource, obj in (("departments", make_department()), ("users", make_user()), ("contacts", make_contact())):
            with self.subTest(resource=resource):
                index = reverse(f"adminpanel:{resource}")
                url = reverse(f"adminpanel:{resource}_delete", args=[obj.pk])
                self.assertContains(csrf.get(index), f'href="{url}"')
                self.assertEqual(csrf.post(url).status_code, 403)
                confirm = csrf.get(url)
                self.assertContains(confirm, "Удалить эту запись?")
                self.assertContains(confirm, str(obj))
                self.assertContains(confirm, 'name="csrfmiddlewaretoken"')
                self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists())
                result = csrf.post(url, {"csrfmiddlewaretoken": csrf.cookies["csrftoken"].value}, follow=True)
                self.assertRedirects(result, index)
                self.assertContains(result, "Запись удалена.")
                self.assertFalse(type(obj).objects.filter(pk=obj.pk).exists())

    def test_period_state_confirmation_names_period_and_flashes_on_change(self):
        period = make_period()
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.dsk)
        index = reverse("adminpanel:periods")
        for verb, label, flash, was_closed in (
            ("close", "больше не смогут", "Отчётный период закрыт.", False),
            ("reopen", "снова смогут", "Отчётный период открыт повторно.", True),
        ):
            with self.subTest(action=verb):
                confirm = reverse(f"adminpanel:confirm_{verb}_period", args=[period.pk])
                submit = reverse(f"adminpanel:{verb}_period", args=[period.pk])
                self.assertContains(csrf.get(index), f'href="{confirm}"')
                page = csrf.get(confirm)
                self.assertContains(page, str(period))
                self.assertContains(page, label)
                self.assertContains(page, f'method="post" action="{submit}"')
                self.assertEqual(csrf.get(submit).status_code, 405)
                self.assertEqual(csrf.post(submit).status_code, 403)
                period.refresh_from_db()
                self.assertEqual(bool(period.closed_at), was_closed)
                page = csrf.post(submit, {"csrfmiddlewaretoken": csrf.cookies["csrftoken"].value}, follow=True)
                self.assertContains(page, flash)
                period.refresh_from_db()
                self.assertEqual(bool(period.closed_at), not was_closed)
        csrf.force_login(make_user(role=Role.LEADERSHIP))
        self.assertEqual(csrf.get(confirm).status_code, 403)

    def test_russian_audit_change_labels_and_values_on_both_routes(self):
        event = make_event(created_by=self.dsk)
        entry = make_audit(self.dsk, subject_id=str(event.pk), action=AuditAction.STATUS_ASSIGNED, changes={
            "execution_status": {"before": ExecutionStatus.DONE, "after": ExecutionStatus.PARTIAL},
            "state": {"before": ReportState.SUBMITTED, "after": ReportState.ACCEPTED},
            "assignments": {"after": [{"is_lead": True}]},
            "role": Role.OFFICIAL, "comment": "<подтверждение>",
        })
        self.client.force_login(self.dsk)
        journal = reverse("plan:detail", args=[event.pk], query={"tab": "journal"})
        for url in (reverse("adminpanel:audit"), journal):
            response = self.client.get(url)
            for label in ("Присвоение статуса", "Статус исполнения", "Было", "Стало",
                          "ЧАСТИЧНО ИСПОЛНЕНО", "Состояние отчёта", "Принят", "Ведущий исполнитель",
                          "Должностное лицо (ректор, проректор)", "&lt;подтверждение&gt;"):
                self.assertContains(response, label)
            for raw in entry.changes.keys() - {"comment"} | {"status_assigned", "is_lead"}:
                self.assertNotContains(response, f"<dt>{raw}</dt>")
            self.assertNotContains(response, "<подтверждение>")
        official = make_user(role=Role.OFFICIAL)
        self.client.force_login(official)
        self.assertContains(self.client.get(reverse("accounts:profile")), "Должностное лицо (ректор, проректор)")
