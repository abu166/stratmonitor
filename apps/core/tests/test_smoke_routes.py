from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import TestCase, override_settings
from django.urls import NoReverseMatch, URLResolver, get_resolver, reverse

from apps.core.enums import ImportStatus, JobStatus, Role
from apps.core.tests.factories import (
    make_assignee, make_current_period, make_department, make_event, make_export, make_import_batch,
    make_personal_event, make_report, make_user, record_export_sources,
)
from apps.core.tests.workbooks import workbook_rows, workbook_upload

EXECUTORS = {Role.DEPT_HEAD, Role.STAFF, Role.OFFICIAL}
REVIEWERS = {Role.ADMIN, Role.DSK}
EXPORTERS = {Role.DSK, Role.LEADERSHIP}


def url_names(patterns, prefix=""):
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            namespace = f"{pattern.namespace}:" if pattern.namespace else ""
            yield from url_names(pattern.url_patterns, prefix + namespace)
        elif pattern.name:
            yield prefix + pattern.name


class RouteSmokeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        department = make_department()
        cls.users = {role: make_user(role=role, department=department if role in {Role.DEPT_HEAD, Role.STAFF} else None)
                     for role in Role}
        dsk = cls.users[Role.DSK]
        cls.event = make_event(created_by=dsk)
        make_assignee(cls.event, department, responsible_user=cls.users[Role.STAFF])
        make_assignee(cls.event, cls.users[Role.OFFICIAL])
        cls.restricted = make_event(created_by=dsk)
        make_assignee(cls.restricted, make_department())
        cls.period = make_current_period()
        make_report(cls.event, cls.period)
        cls.personal = make_personal_event(dsk)
        cls.export = make_export(
            dsk, status=JobStatus.DONE, sources_recorded=True, path=f"exports/{dsk.pk}/smoke.xlsx",
        )
        record_export_sources(cls.export, events=[cls.event])
        cls.workbook = workbook_upload(workbook_rows([["Код", "Название", "Цель"]])).read()
        cls.batch = make_import_batch(dsk, status=ImportStatus.PREVIEWED,
                                      summary={"table": 0, "preview_key": "29c06f8c-ca42-4a7f-a3a3-77816b8b1878"})
        cls.foreign_batch = make_import_batch(make_user(role=Role.DSK))

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=root))
        for name in (self.export.path, self.batch.path):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.workbook)

    def get_status(self, role, url, status):
        with self.subTest(role=role, url=url):
            response = self.client.get(url)
            self.assertEqual(response.status_code, status)
            if response.streaming:
                self.assertTrue(b"".join(response.streaming_content))

    def test_get_every_named_route_without_required_arguments(self):
        restrictions = {
            "plan:tasks": EXECUTORS, "plan:create": {Role.DSK}, "plan:plans": {Role.DSK},
            "plan:plans_create": {Role.DSK}, "plan:directions": {Role.DSK}, "plan:directions_create": {Role.DSK},
            "review": {Role.DSK}, "imports": {Role.DSK}, "exports": EXPORTERS,
            "adminpanel:audit": REVIEWERS, "adminpanel:periods": REVIEWERS, "adminpanel:periods_create": REVIEWERS,
            "adminpanel:contacts": REVIEWERS, "adminpanel:contacts_create": REVIEWERS,
            "adminpanel:settings": {Role.ADMIN}, "adminpanel:users": {Role.ADMIN}, "adminpanel:users_create": {Role.ADMIN},
            "adminpanel:departments": {Role.ADMIN}, "adminpanel:departments_create": {Role.ADMIN},
        }
        exceptions = {"accounts:login": 302, "accounts:logout": 405, "notifications:read_all": 405, "upload_too_large": 413}
        public = {"home", "accounts:profile", "accounts:password_done", "plan:index",
                  "calendar", "contacts", "personal:create", "healthz", "readyz",
                  "accounts:password_request", "accounts:password_requested"}
        routes = {}
        for name in url_names(get_resolver().url_patterns):
            try:
                routes[name] = reverse(name)
            except NoReverseMatch:
                continue
        self.assertEqual(set(routes), public | restrictions.keys() | exceptions.keys())
        for role, user in self.users.items():
            self.client.force_login(user)
            for name, url in routes.items():
                expected = exceptions.get(name, 200 if name in public or role in restrictions.get(name, ()) else 403)
                self.get_status(role, url, expected)

    def test_get_detail_routes_and_scope_checks_for_every_role(self):
        for role, user in self.users.items():
            self.client.force_login(user)
            for tab in ("report", "history", "documents", "chat", "journal"):
                self.get_status(role, reverse("plan:detail", args=[self.event.pk], query={
                    "tab": tab, "period": self.period.pk,
                }), 403 if tab == "chat" and role == Role.ADMIN else 200)
            self.get_status(role, reverse("plan:detail", args=[self.restricted.pk]), 404 if role in EXECUTORS else 200)
            self.get_status(role, reverse("adminpanel:periods_edit", args=[self.period.pk]), 200 if role in REVIEWERS else 403)
            self.get_status(role, reverse("personal:detail", args=[self.personal.pk]), 200 if role == Role.DSK else 404)
            self.get_status(role, reverse("export_download", args=[self.export.pk]),
                            200 if role == Role.DSK else 404 if role in EXPORTERS else 403)
            for name in ("import_mapping", "import_preview"):
                self.get_status(role, reverse(name, args=[self.batch.pk]), 200 if role == Role.DSK else 403)
                self.get_status(role, reverse(name, args=[self.foreign_batch.pk]), 404 if role == Role.DSK else 403)
