from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.core.enums import ExecutionStatus, ReportState, Role
from apps.core.tests.factories import (
    make_attachment, make_current_period, make_event, make_report, make_status_history, make_user,
)
from apps.core.tests.state import REPORT_ROWS, STALE_REVISION, persisted_state
from apps.reports.files import AttachmentStorage
from apps.reports.workflow import ReportWorkflow

from .test_views import pdf


class ReportRevisionTests(TestCase):
    def setUp(self):
        self.actor = make_user(role=Role.DSK)
        self.event, self.period = make_event(), make_current_period()
        self.client.force_login(self.actor)
        self.card = reverse("plan:detail", args=[self.event.pk], query={"period": self.period.pk})
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=self.root))

    def url(self, action):
        return reverse(f"plan:reports:{action}", args=[self.event.pk, self.period.pk])

    def test_missing_and_stale_draft_tokens_never_overwrite(self):
        absent = self.client.get(self.card).context["draft_form"]["revision"].value()
        self.assertEqual(absent, 0)
        response = self.client.post(self.url("draft"), {"executor_comment": "Без версии"})
        self.assertContains(response, "Обязательное поле.")
        self.assertFalse(self.event.reports.exists())
        report = make_report(self.event, self.period)
        response = self.client.post(self.url("draft"), {"revision": absent, "executor_comment": "Устаревший черновик"})
        self.assertContains(response, STALE_REVISION)
        revision = self.client.get(self.card).context["draft_form"]["revision"].value()
        self.assertEqual(revision, report.revision)
        self.assertEqual(self.client.post(self.url("draft"), {
            "revision": revision, "executor_comment": "Актуальный черновик",
        }).status_code, 302)
        before = persisted_state(*REPORT_ROWS)
        response = self.client.post(self.url("submit"), {
            "revision": revision, "executor_comment": "Устаревший черновик",
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"error": STALE_REVISION})
        self.assertEqual(persisted_state(*REPORT_ROWS), before)

    def test_review_conflicts_after_resubmission_and_history_records_examined_revision(self):
        report = make_report(self.event, self.period, state=ReportState.SUBMITTED)
        initial = self.client.get(self.card).context
        initial_revision = initial["status_form"]["revision"].value()
        self.assertEqual(initial_revision, initial["return_form"]["revision"].value())
        workflow = ReportWorkflow(self.actor)
        report = workflow.return_for_rework(report, "Дополните сведения")
        report = workflow.save_draft(report, executor_comment="Новая версия")
        report = workflow.submit(report)
        self.assertGreater(report.revision, initial_revision)
        before = persisted_state(*REPORT_ROWS)
        for action, payload in (
            ("status", {"status-revision": initial_revision, "status-status": ExecutionStatus.DONE}),
            ("return", {"return-revision": initial_revision, "return-comment": "Проверьте сведения"}),
            ("deadline", {"revision": initial_revision, "deadline": self.period.submission_deadline}),
        ):
            with self.subTest(action=action):
                self.assertContains(self.client.post(self.url(action), payload), STALE_REVISION)
                self.assertEqual(persisted_state(*REPORT_ROWS), before)
        self.assertEqual(self.client.post(self.url("status"), {
            "status-revision": report.revision, "status-status": ExecutionStatus.DONE,
        }).status_code, 302)
        self.assertEqual(report.status_history.get().reviewed_revision, report.revision)
        reviewed = report.revision
        report.refresh_from_db()
        self.assertGreater(report.revision, reviewed)

    def test_evidence_upload_and_delete_advance_report_revision(self):
        report = make_report(self.event, self.period)
        before_upload = report.revision
        file = AttachmentStorage.store(report, pdf(), self.actor)
        report.refresh_from_db()
        self.assertGreater(report.revision, before_upload)
        delete = reverse("plan:reports:delete_attachment", args=[self.event.pk, file.pk])
        confirm = reverse("plan:reports:confirm_attachment_delete", args=[self.event.pk, file.pk])
        self.assertEqual(self.client.get(confirm).context["form"]["revision"].value(), report.revision)
        self.assertContains(self.client.post(delete, {"revision": before_upload}), STALE_REVISION)
        self.assertEqual(self.client.post(delete, {"revision": report.revision}).status_code, 302)
        revision = report.revision
        report.refresh_from_db()
        self.assertGreater(report.revision, revision)
        file.refresh_from_db()
        self.assertIsNotNone(file.deleted_at)

    def test_privileged_workflow_reloads_activity_role_and_credential_version(self):
        for field, changed in (("role", Role.ADMIN), ("is_active", False), ("credential_version", 1)):
            with self.subTest(field=field):
                actor = make_user(role=Role.DSK)
                workflow = ReportWorkflow(actor)
                event = make_event()
                report = make_report(event, self.period, state=ReportState.SUBMITTED)
                current = type(actor).objects.get(pk=actor.pk)
                setattr(current, field, changed)
                current.save(update_fields=[field])
                before = persisted_state(*REPORT_ROWS)
                with self.assertRaises(PermissionDenied):
                    workflow.set_status(report, ExecutionStatus.DONE)
                self.assertEqual(persisted_state(*REPORT_ROWS), before)

    def test_protected_report_and_version_relations_and_unique_file_path(self):
        history = make_status_history(make_report(self.event, self.period))
        first = make_attachment(make_report(make_event(), self.period))
        make_attachment(first.event_report, previous=first, version=2)
        for row in (history.event_report, first.event_report, first):
            with self.subTest(model=type(row)), self.assertRaises(ProtectedError), transaction.atomic():
                row.delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_attachment(first.event_report, original_name="Другой документ.pdf", path=first.path)
