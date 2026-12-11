from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

from django.contrib.sessions.models import Session
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.core.tests.form_client import FormClient
from apps.accounts.credentials import credential_token_generator
from apps.accounts.models import Department, User
from apps.audit.models import AuditLog
from apps.audit.services import AuditLogger
from apps.contacts.models import ImportantContact
from apps.core.enums import AuditAction, ExecutionStatus, Half, ReportState, Role
from apps.core.jobs import Job
from apps.core.tests.factories import (
    make_assignee, make_audit, make_contact, make_department, make_event, make_export, make_notification, make_observer, make_period,
    make_personal_event, make_report, make_user,
)
from apps.notifications.models import Notification
from apps.reports.models import ReportingPeriod


class AdministrationTests(TestCase):
    client_class = FormClient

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
        self.client.force_login(self.admin)
        user = make_user()
        url = reverse("adminpanel:password_link", args=[user.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        with self.captureOnCommitCallbacks(execute=True):
            for _ in range(5):
                self.assertEqual(self.client.post(url).status_code, 302)
        self.assertEqual(self.client.post(url).status_code, 429)
        self.assertEqual(len(mail.outbox), 1)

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

    def test_deactivation_retains_owned_data_and_user_delete_is_refused(self):
        self.client.force_login(self.admin)
        for create_owned_data in (make_personal_event, make_export, make_notification, make_audit):
            with self.subTest(model=create_owned_data.__name__):
                user = make_user()
                record = create_owned_data(user)
                delete = reverse("adminpanel:users_delete", args=[user.pk])
                self.assertContains(self.client.post(delete), "Деактивируйте")
                self.assertTrue(User.objects.filter(pk=user.pk).exists())
                self.assertFalse(AuditLog.objects.filter(action=AuditAction.DELETE, subject_id=str(user.pk)).exists())
                self.assertRedirects(self.edit_user(user, is_active=""), reverse("adminpanel:users"))
                user.refresh_from_db()
                self.assertFalse(user.is_active)
                record.refresh_from_db()

    def edit_user(self, user, **data):
        return self.client.post(reverse("adminpanel:users_edit", args=[user.pk]), {
            "email": user.email, "first_name": user.first_name, "last_name": user.last_name,
            "role": user.role, "is_active": "on",
        } | data)

    def test_last_active_admin_cannot_be_deactivated_or_demoted(self):
        make_user(role=Role.ADMIN, is_active=False)
        self.client.force_login(self.admin)
        for changes in ({"is_active": ""}, {"role": Role.STAFF}):
            with self.subTest(changes=changes):
                self.assertContains(self.edit_user(self.admin, **changes), "последнего активного администратора")
                self.admin.refresh_from_db()
                self.assertTrue(self.admin.is_active)
                self.assertEqual((self.admin.role, self.admin.credential_version), (Role.ADMIN, 0))
                self.assertFalse(AuditLog.objects.exists())
        other = make_user(role=Role.ADMIN)
        self.assertRedirects(self.edit_user(other, role=Role.STAFF), reverse("adminpanel:users"))

    def test_credential_changes_revoke_idle_sessions_and_previously_issued_links(self):
        self.client.force_login(self.admin)
        for action in ("suspend", "role", "password_link", "end_sessions"):
            with self.subTest(action=action):
                user = make_user()
                user_client, reset_client = Client(), Client()
                user_client.force_login(user)
                key = user_client.session.session_key
                self.assertEqual(user_client.get(reverse("accounts:profile")).status_code, 200)
                token_url = reverse("accounts:set_password", args=[
                    urlsafe_base64_encode(force_bytes(user.pk)), credential_token_generator.make_token(user),
                ])
                form_url = reset_client.get(token_url).url
                if action == "suspend":
                    self.assertRedirects(self.edit_user(user, is_active=""), reverse("adminpanel:users"))
                    self.assertRedirects(self.edit_user(user), reverse("adminpanel:users"))
                elif action == "role":
                    self.assertRedirects(self.edit_user(user, role=Role.LEADERSHIP), reverse("adminpanel:users"))
                else:
                    url = reverse(f"adminpanel:{action}", args=[user.pk])
                    self.assertEqual(self.client.post(url).status_code, 302)
                user.refresh_from_db()
                self.assertEqual(user.credential_version, 1)
                self.assertEqual(user_client.get(reverse("accounts:profile")).status_code, 302)
                self.assertFalse(Session.objects.filter(session_key=key).exists())
                self.assertFalse(Client().get(token_url).context["validlink"])
                self.assertFalse(reset_client.post(form_url, {
                    "new_password1": "Проверка2026", "new_password2": "Проверка2026",
                }).context["validlink"])
                user_client.force_login(user)
                self.assertEqual(user_client.get(reverse("accounts:profile")).status_code, 200)

    def test_end_sessions_requires_admin_csrf_and_post_and_is_audited(self):
        user = make_user()
        url = reverse("adminpanel:end_sessions", args=[user.pk])
        self.client.force_login(self.dsk)
        self.assertEqual(self.client.post(url).status_code, 403)
        csrf = FormClient(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        self.assertEqual(csrf.get(url).status_code, 405)
        self.assertEqual(csrf.post(url).status_code, 403)
        self.assertFalse(AuditLog.objects.exists())
        edit = reverse("adminpanel:users_edit", args=[user.pk])
        self.assertContains(csrf.get(edit), "Завершить все сеансы")
        self.assertRedirects(csrf.post(url, {"csrfmiddlewaretoken": csrf.cookies["csrftoken"].value}), edit)
        log = AuditLog.objects.get(action=AuditAction.SESSIONS_REVOKED)
        self.assertEqual((log.user_id, log.subject_type, log.subject_id), (self.admin.pk, "user", str(user.pk)))

    def test_audit_view_filters_paginates_and_refuses_writes(self):
        url = reverse("adminpanel:audit")
        entry = make_audit(user=self.admin, action=AuditAction.UPDATE, subject_id="101")
        with patch("django.utils.timezone.now", return_value=entry.created_at):
            for pk in range(26):
                make_audit(user=self.dsk, action=AuditAction.CREATE, subject_id=str(pk))
        for user in (self.admin, self.dsk):
            self.client.force_login(user)
            response = self.client.get(url)
            first = response.context["page"]
            self.assertEqual(len(first["entries"]), 25)
            self.assertContains(response, "Старее")
            older = self.client.get(url + first["older_url"])
            self.assertContains(older, "Новее")
            second = older.context["page"]
            self.assertEqual(len(second["entries"]), 2)
            self.assertFalse({row["pk"] for row in first["entries"]} & {row["pk"] for row in second["entries"]})
            self.assertEqual(self.client.get(url + second["newer_url"]).context["page"]["entries"], first["entries"])
            response = self.client.get(url, {"user": self.admin.pk, "action": AuditAction.UPDATE,
                                            "date_from": timezone.localdate().isoformat()})
            self.assertEqual([row["pk"] for row in response.context["page"]["entries"]], [entry.pk])
            self.assertEqual(self.client.post(url, {"action": "delete"}).status_code, 405)

    def test_audit_range_uses_inclusive_almaty_civil_day(self):
        day = date(2026, 9, 30)
        start = datetime(2026, 9, 29, 19, tzinfo=UTC)
        entries = []
        for stamp in (start - timedelta(microseconds=1), start, start + timedelta(hours=24, microseconds=-1),
                      start + timedelta(days=1)):
            with patch("django.utils.timezone.now", return_value=stamp):
                entries.append(make_audit(self.dsk))
        self.client.force_login(self.dsk)
        page = self.client.get(reverse("adminpanel:audit"), {"date_from": day, "date_to": day}).context["page"]
        self.assertEqual([row["pk"] for row in page["entries"]], [entries[2].pk, entries[1].pk])

    def test_user_crud_audits_mobile_change_without_storing_numbers(self):
        self.client.force_login(self.admin)
        first, second = "+7 701 234 56 78", "+7 702 345 67 89"
        data = {"email": "new-user@university.test", "first_name": "Имя", "last_name": "Фамилия",
                "role": Role.STAFF, "phone_mobile": first}
        self.assertEqual(self.client.post(reverse("adminpanel:users_create"), data).status_code, 302)
        user = User.objects.get(email=data["email"])
        self.assertEqual(self.client.post(reverse("adminpanel:users_edit", args=[user.pk]), data | {
            "phone_mobile": second,
        }).status_code, 302)
        self.assertEqual(self.client.post(reverse("adminpanel:users_delete", args=[user.pk])).status_code, 302)
        entries = AuditLog.objects.filter(subject_type="user", subject_id=str(user.pk))
        self.assertCountEqual(entries.values_list("action", flat=True),
                              [AuditAction.CREATE, AuditAction.UPDATE, AuditAction.DELETE])
        for entry in entries:
            self.assertTrue(entry.changes["phone_mobile_changed"])
            self.assertNotIn("phone_mobile", entry.changes)
            self.assertNotIn(second, str(entry.changes))
            self.assertNotIn(first, str(entry.changes))

    def test_legacy_mobile_values_are_redacted_for_dsk_and_audit_is_preserved(self):
        mobile = "+7 701 234 56 78"
        entry = make_audit(self.admin, subject_type="user", changes={
            "phone_mobile": {"before": "", "after": mobile},
        })
        url = reverse("adminpanel:audit")
        self.client.force_login(self.dsk)
        response = self.client.get(url)
        self.assertNotContains(response, mobile)
        self.assertContains(response, "Мобильный телефон изменён")
        self.assertEqual(response.context["page"]["entries"][0]["changes"], {"phone_mobile_changed": True})
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(url), mobile)
        entry.refresh_from_db()
        self.assertEqual(entry.changes["phone_mobile"]["after"], mobile)

    def test_event_journal_omits_request_metadata_even_for_an_observer(self):
        from django.test import RequestFactory

        event = make_event()
        observer = make_user()
        make_observer(event, observer)
        request = RequestFactory().post("/", REMOTE_ADDR="192.0.2.19", HTTP_USER_AGENT="PrivateUserAgent")
        request.user = self.dsk
        AuditLogger.record(AuditAction.UPDATE, event, request=request, changes={"title": "Изменение журнала"})
        self.client.force_login(observer)
        response = self.client.get(reverse("plan:detail", args=[event.pk]), {"tab": "journal"})
        self.assertContains(response, "Изменение журнала")
        entry = response.context["journal"]["entries"][0]
        for field, value in (("ip", "192.0.2.19"), ("user_agent", "PrivateUserAgent")):
            self.assertNotIn(field, entry)
            self.assertNotContains(response, value)
        self.client.force_login(self.dsk)
        response = self.client.get(reverse("adminpanel:audit"))
        self.assertContains(response, "192.0.2.19")
        self.assertContains(response, "PrivateUserAgent")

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

    @patch("django.utils.timezone.now", return_value=datetime(2026, 9, 15, tzinfo=UTC))
    def test_period_deadline_edit_validates_overrides_and_notifies_only_affected_editors(self, _now):
        from django.core.exceptions import ValidationError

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

    @override_settings(JOBS_EAGER=False)
    @patch("django.utils.timezone.now", return_value=datetime(2026, 9, 15, tzinfo=UTC))
    def test_period_deadline_change_only_notifies_open_obligations_in_that_period(self, _now):
        period = make_period()
        other_period = make_period(half=Half.SECOND)
        eligible = []
        for state in (None, ReportState.DRAFT, ReportState.RETURNED, ReportState.SUBMITTED, ReportState.ACCEPTED):
            official = make_user(role=Role.OFFICIAL)
            event = make_event()
            make_assignee(event, official)
            if state is not None:
                make_report(event, period, state=state)
            make_report(event, other_period, state=ReportState.DRAFT if state == ReportState.ACCEPTED else ReportState.ACCEPTED)
            if state in (None, ReportState.DRAFT, ReportState.RETURNED):
                eligible.append((event.pk, official.pk))

        self.client.force_login(self.dsk)
        url = reverse("adminpanel:periods_edit", args=[period.pk])
        data = {"year": period.year, "half": period.half, "submission_opens_on": period.submission_opens_on.isoformat()}
        with self.captureOnCommitCallbacks(execute=True):
            self.assertRedirects(self.client.post(url, data | {"submission_deadline": "2026-10-03"}),
                                 reverse("adminpanel:periods"))
        notices = Notification.objects.filter(kind="DeadlineChanged", period=period)
        self.assertCountEqual(notices.values_list("event_id", "user_id"), eligible)
        self.client.post(reverse("adminpanel:close_period", args=[period.pk]))
        with self.captureOnCommitCallbacks(execute=True):
            self.assertRedirects(self.client.post(url, data | {"submission_deadline": "2026-10-04"}),
                                 reverse("adminpanel:periods"))
        self.assertCountEqual(notices.values_list("event_id", "user_id"), eligible)
        self.assertCountEqual(
            (job.payload["user_id"] for job in Job.objects.filter(name="send_mail")),
            (user_id for _, user_id in eligible),
        )

    def test_resource_deletions_show_confirmation_and_flash_after_csrf_post(self):
        csrf = FormClient(enforce_csrf_checks=True)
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
        csrf = FormClient(enforce_csrf_checks=True)
        csrf.force_login(self.dsk)
        index = reverse("adminpanel:periods")
        for verb, label, flash, was_closed in (
            ("close", "больше не смогут", "Отчётный период закрыт.", False),
            ("reopen", "снова смогут", "Отчётный период открыт повторно.", True),
        ):
            with self.subTest(action=verb):
                period = make_period(year=2026 + was_closed, closed_at=timezone.now() if was_closed else None)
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
        entry = AuditLogger.record(AuditAction.STATUS_ASSIGNED, event, actor=self.dsk, changes={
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
                          "ЧАСТИЧНО ИСПОЛНЕНО", "Состояние отчёта", "Принят", "Главный исполнитель",
                          "Должностное лицо (ректор, проректор)", "&lt;подтверждение&gt;"):
                self.assertContains(response, label)
            for raw in entry.changes.keys() - {"comment"} | {"status_assigned", "is_lead"}:
                self.assertNotContains(response, f"<dt>{raw}</dt>")
            self.assertNotContains(response, "<подтверждение>")
        official = make_user(role=Role.OFFICIAL)
        self.client.force_login(official)
        self.assertContains(self.client.get(reverse("accounts:profile")), "Должностное лицо (ректор, проректор)")

    def test_user_edits_cannot_invalidate_live_assignments_or_headship(self):
        from apps.core.tests.state import PLAN_ROWS, persisted_state

        self.client.force_login(self.admin)
        for scenario, field, message in (
            ("official", "role", "Сначала снимите назначения"),
            ("responsible", "department", "Сначала смените ответственного"),
            ("head", "department", "Сначала смените руководителя"),
        ):
            with self.subTest(scenario=scenario):
                department = make_department()
                if scenario == "official":
                    user = make_user(role=Role.OFFICIAL)
                    make_assignee(make_event(), user)
                elif scenario == "responsible":
                    user = make_user(department=department)
                    make_assignee(make_event(), department, responsible_user=user)
                else:
                    user = make_user(role=Role.DEPT_HEAD, department=department)
                    department.head_user = user
                    department.save(update_fields=["head_user"])
                foreign = make_department()
                before = persisted_state(User, Department, *PLAN_ROWS)
                response = self.edit_user(user, **{"department": department.pk if user.department_id else "",
                                                   field: Role.STAFF if field == "role" else foreign.pk})
                self.assertIn(message, response.context["form"].errors[field][0])
                if scenario == "responsible":
                    self.assertContains(response, "руководитель департамента или ДСК")
                    self.assertContains(response, reverse("plan:index", query={"executor": user.pk}))
                self.assertEqual(persisted_state(User, Department, *PLAN_ROWS), before)

    def test_user_security_actions_have_named_read_only_confirmation(self):
        target = make_user(first_name="Анна", last_name="Соколова")
        self.client.force_login(self.admin)
        listing = self.client.get(reverse("adminpanel:users"))
        self.assertContains(listing, 'href="/administration/users/" aria-current="page"')
        editor = self.client.get(reverse("adminpanel:users_edit", args=[target.pk]))
        for route, description in (
            ("confirm_end_sessions", "Ему потребуется войти снова."),
            ("confirm_password_link", "ранее отправленные ссылки перестанут действовать"),
        ):
            url = reverse(f"adminpanel:{route}", args=[target.pk])
            self.assertContains(editor, url)
            confirmation = self.client.get(url)
            self.assertContains(confirmation, target.get_full_name())
            self.assertContains(confirmation, description)
            target.refresh_from_db()
            self.assertEqual(target.credential_version, 0)
        self.client.force_login(self.dsk)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_period_list_displays_reporting_dates_and_intake_status(self):
        self.client.force_login(self.admin)
        today = timezone.localdate()
        closed = make_period(year=today.year - 1, closed_at=timezone.now())
        opened = make_period(year=today.year, submission_opens_on=today - timedelta(days=1),
                             submission_deadline=today + timedelta(days=1))
        future = make_period(year=today.year + 1, half=Half.SECOND)
        page = self.client.get(reverse("adminpanel:periods"))
        for period, status in ((closed, "Приём закрыт"), (opened, "Приём открыт"), (future, "Приём начнётся")):
            self.assertContains(page, str(period))
            self.assertContains(page, f"{period.date_range} · {status}")

    @patch("django.utils.timezone.now", return_value=datetime(2026, 9, 30, 19, tzinfo=UTC))
    def test_user_creation_and_edit_record_exact_audit_context(self, now):
        from apps.core.tests.state import AUDIT_REQUEST, assert_audit

        self.client.force_login(self.admin)
        data = {"email": "audit-user@university.test", "first_name": "Анна", "last_name": "Смирнова",
                "role": Role.STAFF, "position": "Сотрудник"}
        self.assertEqual(self.client.post(reverse("adminpanel:users_create"), data, **AUDIT_REQUEST).status_code, 302)
        user = User.objects.get(email=data["email"])
        assert_audit(self, self.admin, user, AuditAction.CREATE, {
            field: {"before": None, "after": value} for field, value in data.items()
        } | {
            "is_active": {"before": None, "after": False},
            "phone_mobile_changed": False,
            **{field: {"before": None, "after": ""} for field in ("patronymic", "phone_internal")},
        }, now())
        self.assertEqual(self.client.post(reverse("adminpanel:users_edit", args=[user.pk]),
                                          data | {"position": "Специалист"}, **AUDIT_REQUEST).status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.position, "Специалист")
        assert_audit(self, self.admin, user, AuditAction.UPDATE,
                     {"position": {"before": "Сотрудник", "after": "Специалист"}}, now())
