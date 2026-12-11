from django.core.exceptions import PermissionDenied, ValidationError
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse

from apps.core.enums import Role
from apps.core.models import SystemSettings
from apps.core.tests.factories import make_department, make_period, make_user
from apps.reports.models import ReportingPeriod
from apps.core.tests.state import STALE_REVISION


IMMUTABLE_PERIOD_MESSAGE = "Год и полугодие созданного периода изменить нельзя"
HEAD_INELIGIBLE = "Пользователь больше не может быть руководителем этого департамента"


def user_payload(user, **kwargs):
    return {
        "email": user.email, "first_name": user.first_name, "last_name": user.last_name, "role": user.role,
        "department": user.department_id or "", "is_active": "on" if user.is_active else "",
    } | kwargs


class AdminRevisionTests(TestCase):
    def setUp(self):
        self.admin = make_user(role=Role.ADMIN)
        self.client.force_login(self.admin)

    def test_user_stale_form_cannot_reactivate_account(self):
        user = make_user()
        url = reverse("adminpanel:users_edit", args=[user.pk])
        revision = self.client.get(url).context["form"]["revision"].value()
        payload = user_payload(user, revision=revision, phone_mobile="+7 701 234 56 78")
        user.is_active = False
        user.save(update_fields=["is_active"])
        self.assertContains(self.client.post(url, payload), STALE_REVISION)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertEqual(user.phone_mobile, "")

    def test_period_identity_is_immutable_in_forms_model_and_queryset(self):
        period = make_period()
        url = reverse("adminpanel:periods_edit", args=[period.pk])
        form = self.client.get(url).context["form"]
        self.assertTrue(form.fields["year"].disabled)
        self.assertTrue(form.fields["half"].disabled)
        payload = {"year": period.year + 1, "half": period.half, "revision": period.revision,
                   "submission_opens_on": period.submission_opens_on, "submission_deadline": period.submission_deadline}
        self.assertContains(self.client.post(url, payload), IMMUTABLE_PERIOD_MESSAGE)
        period.year += 1
        for action in (period.clean, period.save, lambda: ReportingPeriod.objects.filter(pk=period.pk).update(half=2)):
            with self.assertRaisesMessage(ValidationError, IMMUTABLE_PERIOD_MESSAGE):
                action()
        period.refresh_from_db()
        self.assertNotEqual(period.year, payload["year"])

    def test_stale_period_close_and_department_edit(self):
        period = make_period()
        url = reverse("adminpanel:close_period", args=[period.pk])
        confirm = reverse("adminpanel:confirm_close_period", args=[period.pk])
        revision = self.client.get(confirm).context["form"]["revision"].value()
        period.save(update_fields=["submission_deadline"])
        self.assertContains(self.client.post(url, {"revision": revision}), STALE_REVISION)
        period.refresh_from_db()
        self.assertIsNone(period.closed_at)

        department = make_department()
        url = reverse("adminpanel:departments_edit", args=[department.pk])
        revision = self.client.get(url).context["form"]["revision"].value()
        department.room = "204"
        department.save(update_fields=["room"])
        self.assertContains(self.client.post(url, {
            "revision": revision, "name": department.name, "short_name": department.short_name, "room": "101",
        }), STALE_REVISION)
        department.refresh_from_db()
        self.assertEqual(department.room, "204")

    def test_stale_settings_form_rejects_overwriting_first_save(self):
        url = reverse("adminpanel:settings")
        initial = self.client.get(url).context["form"]["revision"].value()
        payload = {"revision": initial, "organization_name": "Университет", "partial_weight": "0,75", "max_upload_mb": 1}
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        self.assertContains(self.client.post(url, payload | {"partial_weight": "0,2"}), STALE_REVISION)
        self.assertEqual(str(SystemSettings.objects.get().partial_weight), "0.750")

    def test_head_eligibility_is_checked_again_and_headed_department_prevents_role_change(self):
        department = make_department()
        head = make_user(department=department, role=Role.DEPT_HEAD)
        url = reverse("adminpanel:departments_edit", args=[department.pk])
        form = self.client.get(url).context["form"]
        self.assertIn(head, form.fields["head_user"].queryset)
        payload = {"head_user": head.pk, "name": department.name,
                   "short_name": department.short_name, "revision": form["revision"].value(), "is_active": "on"}
        head.role = Role.STAFF
        head.save(update_fields=["role"])
        self.assertContains(self.client.post(url, payload), HEAD_INELIGIBLE)
        department.refresh_from_db()
        self.assertIsNone(department.head_user_id)
        head.role = Role.DEPT_HEAD
        head.save(update_fields=["role"])
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        edit = reverse("adminpanel:users_edit", args=[head.pk])
        self.assertContains(self.client.post(edit, user_payload(head) | {
            "revision": head.revision, "role": Role.STAFF,
        }), "Сначала смените руководителя в карточке департамента.")
        head.refresh_from_db()
        self.assertEqual(head.role, Role.DEPT_HEAD)

    def test_admin_deletion_advances_revisions_of_unlinked_accounts_and_departments(self):
        department = make_department()
        head = make_user(department=department, role=Role.DEPT_HEAD)
        department.head_user = head
        department.save(update_fields=["head_user"])
        department_revision = department.revision
        self.assertEqual(self.client.post(reverse("adminpanel:users_delete", args=[head.pk]), {
            "revision": head.revision,
        }).status_code, 302)
        department.refresh_from_db()
        self.assertIsNone(department.head_user_id)
        self.assertGreater(department.revision, department_revision)

        member = make_user(department=department)
        member_revision = member.revision
        self.assertEqual(self.client.post(reverse("adminpanel:departments_delete", args=[department.pk]), {
            "revision": department.revision,
        }).status_code, 302)
        member.refresh_from_db()
        self.assertIsNone(member.department_id)
        self.assertGreater(member.revision, member_revision)

    def test_user_admin_write_revalidates_an_actor_loaded_before_revocation(self):
        target = make_user()
        url = reverse("adminpanel:users_edit", args=[target.pk])
        request = RequestFactory().post(url, user_payload(target, revision=target.revision, phone_mobile="203"))
        request.user = self.admin
        current = type(self.admin).objects.get(pk=self.admin.pk)
        current.credential_version += 1
        current.save(update_fields=["credential_version"])
        route = resolve(url)
        with self.assertRaises(PermissionDenied):
            route.func(request, **route.kwargs)
        target.refresh_from_db()
        self.assertEqual(target.phone_mobile, "")
