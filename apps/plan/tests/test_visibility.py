from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from django.utils import timezone

from apps.core.enums import Role
from apps.core.tests.factories import make_assignee, make_department, make_event, make_observer, make_user
from apps.plan.models import Event


class VisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dept_a, cls.dept_b = make_department(), make_department()
        cls.head = make_user(role=Role.DEPT_HEAD, department=cls.dept_a)
        cls.staff = make_user(department=cls.dept_b)
        cls.official = make_user(role=Role.OFFICIAL, department=cls.dept_a)
        cls.observer = make_user()
        cls.unassigned = make_user(is_staff=True, is_superuser=True)
        cls.inactive = make_user(role=Role.ADMIN, is_active=False)
        cls.a = make_event()
        cls.b = make_event()
        cls.department_only = make_event()
        make_assignee(cls.department_only, cls.dept_a)
        cls.collision = make_event()
        other_official = make_user(role=Role.OFFICIAL)
        collision_department = make_department(pk=other_official.pk)
        cls.collision_reader = make_user(department=collision_department)
        make_assignee(cls.collision, other_official)
        cls.personal = make_event()
        cls.deleted = make_event(deleted_at=timezone.now())
        make_assignee(cls.a, cls.dept_a)
        make_assignee(cls.b, cls.dept_b)
        make_assignee(cls.a, cls.official)
        make_assignee(cls.personal, cls.official)
        make_observer(cls.a, cls.official)
        make_observer(cls.b, cls.observer)
        make_observer(cls.deleted, cls.observer)

    def test_department_personal_and_observer_paths(self):
        for user, visible in (
            (self.head, [self.a, self.department_only]), (self.staff, [self.b]), (self.official, [self.a, self.personal, self.department_only]),
            (self.collision_reader, []),
            (self.observer, [self.b]), (self.unassigned, []), (self.inactive, []), (AnonymousUser(), []),
        ):
            with self.subTest(user=user):
                self.assertCountEqual(Event.objects.visible_to(user), visible)

    def test_global_roles_see_every_live_event(self):
        for role in (Role.ADMIN, Role.DSK, Role.LEADERSHIP):
            with self.subTest(role=role):
                self.assertCountEqual(Event.objects.visible_to(make_user(role=role)), [
                    self.a, self.b, self.personal, self.department_only, self.collision,
                ])
