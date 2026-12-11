from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.calendar_app.models import PersonalEvent
from apps.core.enums import Role
from apps.core.tests.factories import (
    make_contact, make_department, make_event, make_notification, make_period, make_personal_event, make_user,
)
from apps.core.tests.state import PLAN_ROWS, REPORT_ROWS, persisted_state
from apps.contacts.models import ImportantContact
from apps.exports.models import Export
from apps.notifications.models import Notification
from apps.reports.models import EventReport, ReportingPeriod


class PostForms(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.forms = []
        self.current = None
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form" and attrs.get("method", "").lower() == "post":
            self.current = {"action": attrs.get("action"), "token": None, "hidden": {}}
            self.forms.append(self.current)
        if tag == "input" and self.current is not None and attrs.get("type") == "hidden":
            if attrs.get("name") == "csrfmiddlewaretoken":
                self.current["token"] = attrs.get("value")
            elif attrs.get("name") in {"revision", "token"}:
                self.current["hidden"][attrs["name"]] = attrs.get("value")

    def handle_endtag(self, tag):
        if tag == "form":
            self.current = None


@override_settings(JOBS_EAGER=False)
class WriteBoundaryTests(TestCase):
    def test_protected_writes_reject_safe_methods_and_invalid_csrf_before_mutation(self):
        actor = make_user(role=Role.DSK)
        event = make_event(created_by=actor)
        period = make_period(year=2024)
        personal = make_personal_event(actor)
        notification = make_notification(actor)
        contact = make_contact()
        route = reverse("plan:detail", args=[event.pk], query={"period": period.pk})
        chat = reverse("plan:detail", args=[event.pk], query={"tab": "chat"})
        profile = reverse("accounts:profile")
        contact_delete = reverse("adminpanel:contacts_delete", args=[contact.pk])
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=root))
        cases = (
            (profile, profile, {"mail_optional": "on"},
             lambda: User.objects.get(pk=actor.pk).mail_optional is True),
            (route, reverse("plan:reports:draft", args=[event.pk, period.pk]), {"actual_binary": "yes"},
             lambda: EventReport.objects.get(event=event, reporting_period=period).actual_binary is True),
            (chat, reverse("plan:chat:post", args=[event.pk]), {"body": "Проверка формы"},
             lambda: event.messages.filter(body="Проверка формы", user=actor).exists()),
            (reverse("personal:edit", args=[personal.pk]), reverse("personal:edit", args=[personal.pk]),
             {"title": "Новая встреча", "starts_at": "2026-12-16T11:00"},
             lambda: PersonalEvent.objects.get(pk=personal.pk).title == "Новая встреча"),
            (route, reverse("notifications:read", args=[notification.pk]), {},
             lambda: Notification.objects.get(pk=notification.pk).read_at is not None),
            (contact_delete, contact_delete, {}, lambda: not ImportantContact.objects.filter(pk=contact.pk).exists()),
            (reverse("exports"), reverse("exports"), {"format": "xlsx", "start": "2026-01-01", "end": "2026-12-31"},
             lambda: Export.objects.filter(user=actor, format="xlsx").exists()),
        )
        models = (*PLAN_ROWS, *REPORT_ROWS, User, PersonalEvent, ImportantContact, Export, ReportingPeriod)
        for form_url, write_url, payload, changed in cases:
            with self.subTest(route=write_url):
                client = Client(enforce_csrf_checks=True)
                client.force_login(actor)
                form_page = client.get(form_url)
                self.assertEqual(form_page.status_code, 200)
                forms = PostForms(form_page).forms
                selected = next(form for form in forms if (form["action"] or form_url).split("?")[0] == write_url)
                payload |= selected["hidden"]
                for form in forms:
                    self.assertTrue(form["token"], form["action"])
                before = persisted_state(*models, root=root)
                for method in (client.get, client.head):
                    self.assertIn(method(write_url, payload).status_code, (200, 405))
                    self.assertEqual(persisted_state(*models, root=root), before)
                for token in ({}, {"csrfmiddlewaretoken": "x" * 32}):
                    with self.captureOnCommitCallbacks(execute=True) as callbacks:
                        rejected = client.post(write_url, payload | token)
                    self.assertEqual(rejected.status_code, 403)
                    self.assertEqual(callbacks, [])
                    self.assertEqual(persisted_state(*models, root=root), before)
                self.assertEqual(client.post(write_url, payload | {
                    "csrfmiddlewaretoken": client.cookies[settings.CSRF_COOKIE_NAME].value,
                }).status_code, 302)
                self.assertTrue(changed())

    def test_profile_and_non_admin_user_edit_cannot_assign_privileges(self):
        department, foreign = make_department(), make_department()
        actor = make_user(role=Role.STAFF, department=department, mail_optional=False,
                          is_staff=True, is_superuser=True)
        other = make_user(department=foreign)
        self.client.force_login(actor)
        profile = reverse("accounts:profile")
        form = self.client.get(profile).context["form"]
        self.assertEqual(set(form.fields), {"mail_optional", "show_mobile_in_contacts", "revision"})
        self.assertEqual(self.client.post(profile, {
            "mail_optional": "on", "department": foreign.pk, "is_active": "", "role": Role.ADMIN,
            "email": "forged@university.test", "user": other.pk, "revision": form["revision"].value(),
        }).status_code, 302)
        actor.refresh_from_db()
        self.assertEqual((actor.mail_optional, actor.department_id, actor.is_active, actor.role),
                         (True, department.pk, True, Role.STAFF))
        before = persisted_state(User)
        self.assertEqual(self.client.post(reverse("adminpanel:users_edit", args=[other.pk]), {
            "email": other.email, "first_name": "Изменённое имя", "last_name": other.last_name,
            "role": Role.ADMIN, "department": department.pk, "is_active": "on",
        }).status_code, 403)
        self.assertEqual(persisted_state(User), before)

    def test_write_forms_explicitly_allow_only_expected_fields(self):
        from apps.accounts import forms as accounts
        from apps.adminpanel import forms as admin
        from apps.calendar_app import forms as calendar
        from apps.chat.forms import MessageForm
        from apps.core.forms import DeleteForm
        from apps.exports import forms as exports
        from apps.imports import forms as imports
        from apps.notifications import forms as notifications
        from apps.plan import forms as plan
        from apps.reports import forms as reports

        for form, fields in (
            (accounts.EmailLoginForm, "username password"),
            (accounts.PasswordSetupForm, "new_password1 new_password2"),
            (accounts.MailPreferenceForm, "mail_optional show_mobile_in_contacts revision"),
            (admin.UserForm, "email first_name last_name patronymic role department position phone_mobile phone_internal is_active revision"),
            (admin.DepartmentForm, "name short_name landline room email head_user is_active revision"),
            (admin.PeriodForm, "year half submission_opens_on submission_deadline revision"),
            (admin.ImportantContactForm, "title phone note sort"),
            (admin.SystemSettingsForm, "organization_name partial_weight mail_optional_default max_upload_mb revision"),
            (calendar.PersonalEventForm, "title notes starts_at ends_at remind_at"),
            (MessageForm, "body token"),
            (exports.ExportRequestForm, "direction department status format start end plan_year year token"),
            (imports.ImportUploadForm, "file"),
            (imports.BuildPreviewForm, "mapping_key preview_key"),
            (imports.ExchangePlanForm, "plan mapping_key"),
            (imports.ImportCommitForm, "apply_statuses preview_key"),
            (plan.PlanForm, "title year_from year_to approval_ref approved_at is_active"),
            (plan.DirectionForm, "strategic_plan number title description color"),
            (plan.EventForm, "direction code title description target_type target_value unit target_year deadline observers revision"),
            (plan.ResponsibleForm, "responsible_user revision"),
            (plan.AssignmentForm, "department official responsible_user is_lead"),
            (reports.ReportDraftForm, "actual_value actual_binary executor_comment attachments revision"),
            (reports.ReportSubmitForm, "actual_value actual_binary executor_comment attachments revision"),
            (reports.StatusForm, "status comment reason revision"),
            (reports.ReturnForm, "comment revision"),
            (reports.DeadlineForm, "deadline revision"),
            (calendar.PersonalEventCreateForm, "title notes starts_at ends_at remind_at token"),
            (calendar.PersonalEventEditForm, "title notes starts_at ends_at remind_at revision"),
            (exports.RegenerateExportForm, "token"),
            *[(form, "revision") for form in (
                accounts.PasswordLinkForm, admin.ClosePeriodForm, admin.ReopenPeriodForm, admin.RevokeSessionsForm,
                calendar.PersonalEventDeleteForm, reports.ReopenForm, reports.AttachmentDeleteForm,
            )],
            *[(form, "") for form in (accounts.SignOutForm, DeleteForm, notifications.MarkReadForm, notifications.MarkAllReadForm)],
        ):
            with self.subTest(form=form.__name__):
                self.assertEqual(set(form.base_fields), set(fields.split()))
        mapping = imports.ImportMappingForm(headers=["Код", "Название", "Направление"])
        self.assertEqual(set(mapping.fields), {
            "mapping_key", "plan", "period", "code", "title", "direction", "executors", "target", "unit",
            "deadline", "actual", "status", "comment",
        })
