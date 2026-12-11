from django.core.paginator import Paginator
from django.db.models import QuerySet
from django.test import TestCase
from django.urls import reverse

from apps.contacts.queries import directory
from apps.core.tests.factories import make_contact, make_department, make_user


class ContactDirectoryTests(TestCase):
    def test_tabs_search_and_links(self):
        department = make_department(name="Академическое развитие", landline="+7 (7172) 333-222",
                                     email="office@university.test", room="204")
        employee = make_user(department=department, last_name="Садыкова", position="Координатор",
                             phone_mobile="+7 (700) 123-45-67", phone_internal="246", show_mobile_in_contacts=True)
        inactive = make_user(department=department, last_name="Неактивный", is_active=False)
        department.head_user = inactive
        department.save()
        contact = make_contact(title="Медпункт", phone="103")
        self.client.force_login(employee)
        url = reverse("contacts")
        for query in ("садыкова", "КООРДИНАТОР", "академическое", "123-45", "+77001234567"):
            response = self.client.get(url, {"tab": "staff", "q": query})
            self.assertContains(response, employee.get_full_name())
            self.assertContains(response, 'href="tel:+77001234567"')
            self.assertContains(response, 'href="tel:246"')
            self.assertContains(response, f'href="mailto:{employee.email}"')
            self.assertNotContains(response, "Неактивный")
        response = self.client.get(url, {"tab": "departments", "q": "РАЗВИТИЕ"})
        self.assertContains(response, department.name)
        self.assertContains(response, department.room)
        self.assertContains(response, 'href="tel:+77172333222"')
        self.assertContains(response, 'href="mailto:office@university.test"')
        self.assertContains(response, f"{inactive.get_full_name()} · неактивен")
        self.assertContains(self.client.get(url, {"tab": "important", "q": "103"}), contact.title)


    def test_cyrillic_and_phone_filters_run_in_database_before_pagination(self):
        for number in range(30):
            make_user(last_name=f"Посторонний {number:02}", phone_mobile="+7 (701) 222-33-44", show_mobile_in_contacts=True)
        matching = [
            make_user(last_name=f"Семёнова {number:02}", phone_mobile="+7 (701) 222-33-44", show_mobile_in_contacts=True)
            for number in range(27)
        ]
        rows = directory("staff", "СЕМЁНОВА 2223344")
        self.assertIsInstance(rows, QuerySet)
        with self.assertNumQueries(2):
            page = Paginator(rows, 25).page(2)
            self.assertEqual(list(page), matching[-2:])
        self.assertEqual(page.paginator.count, 27)
        self.assertEqual(list(directory("staff", "+7 (701) 222-33-44")), list(directory("staff", "77012223344")))

    def test_inactive_department_and_recorded_inactive_head_appear_in_department_search(self):
        inactive_department = make_department(name="Архивный департамент", is_active=False)
        head = make_user(department=inactive_department, last_name="Касымова", is_active=False)
        inactive_department.head_user = head
        inactive_department.save(update_fields=["head_user"])
        self.client.force_login(make_user())
        url = reverse("contacts")
        response = self.client.get(url, {"tab": "departments", "q": "КАСЫМОВА"})
        self.assertContains(response, inactive_department.name)
        self.assertContains(response, "Неактивный департамент")
        self.assertContains(response, f"{head.get_full_name()} · неактивен")
        response = self.client.get(url, {"tab": "staff", "q": "КАСЫМОВА"})
        self.assertNotContains(response, head.get_full_name())

    def test_mobile_consent_controls_search_and_display_and_can_be_revoked(self):
        employee = make_user(phone_mobile="+7 (701) 123-45-67", last_name="Садыкова")
        viewer = make_user(last_name="Ким")
        self.client.force_login(viewer)
        url = reverse("contacts")
        self.assertNotContains(self.client.get(url, {"tab": "staff", "q": "садыкова"}), "701")
        self.assertNotContains(self.client.get(url, {"tab": "staff", "q": "77011234567"}), employee.get_full_name())
        self.client.force_login(employee)
        profile = reverse("accounts:profile")
        self.assertRedirects(self.client.post(profile, {
            "show_mobile_in_contacts": "on", "revision": employee.revision,
        }), profile)
        self.client.force_login(viewer)
        self.assertContains(self.client.get(url, {"tab": "staff", "q": "77011234567"}), 'href="tel:+77011234567"')
        self.client.force_login(employee)
        employee.refresh_from_db()
        self.assertRedirects(self.client.post(profile, {"revision": employee.revision}), profile)
        self.client.force_login(viewer)
        self.assertNotContains(self.client.get(url, {"tab": "staff", "q": "77011234567"}), 'href="tel:+77011234567"')
