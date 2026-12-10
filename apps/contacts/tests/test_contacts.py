from django.test import TestCase
from django.urls import reverse

from apps.core.tests.factories import make_contact, make_department, make_user


class ContactDirectoryTests(TestCase):
    def test_tabs_search_and_links(self):
        department = make_department(name="Академическое развитие", landline="+7 (7172) 333-222",
                                     email="office@university.test", room="204")
        employee = make_user(department=department, last_name="Садыкова", position="Координатор",
                             phone_mobile="+7 (700) 123-45-67", phone_internal="246")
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
        self.assertNotContains(response, "Неактивный")
        self.assertContains(self.client.get(url, {"tab": "important", "q": "103"}), contact.title)
