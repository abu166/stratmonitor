from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.test import TestCase
from django.utils import timezone

from apps.adminpanel.forms import PeriodForm
from apps.chat.services import post_message
from apps.core.enums import ImportStatus, Role, TargetType
from apps.core.retention import artifact_remover, delete_batches
from apps.core.tests.factories import (
    make_assignee, make_event, make_export, make_import_batch, make_import_row,
    make_period, make_report, make_user,
)
from apps.exports.data import ExportData
from apps.exports.models import Export
from apps.imports.commit import ImportCommitter
from apps.imports.preview import ImportPreview, import_unit, decimal_text
from apps.notifications.models import WEEKLY_DIGEST
from apps.notifications.scheduled import WeeklyDigest
from apps.reports.files import AttachmentStorage
from apps.reports.forms import ReportDraftForm
from apps.reports.models import Attachment, EventReport
from apps.reports.workflow import ReportWorkflow


class IntegrityProbes(TestCase):
    def test_stale_review_applies_to_different_submission(self):
        event = make_event()
        period = make_period(year=2026)
        report = make_report(event, period)
        workflow = ReportWorkflow(event.created_by, mail=False)
        workflow.save_draft(report, actual_binary=False)
        reviewed = workflow.submit(report)
        workflow.return_for_rework(reviewed, "Уточнить результат")
        workflow.save_draft(report, actual_binary=True)
        workflow.submit(report)
        final = workflow.set_status(reviewed, "done")
        self.assertEqual((reviewed.actual_binary, final.actual_binary, final.state), (False, True, "accepted"))

    def test_import_preview_does_not_invalidate_on_draft_write(self):
        event = make_event(target_type=TargetType.AMOUNT, target_value=Decimal("100"), unit="тг")
        period = make_period()
        report = make_report(event, period, actual_value=15)
        actor = event.created_by
        raw = {"code": event.code, "actual": "20", "comment": "Из файла"}
        row, = ImportPreview(actor, event.strategic_plan, period).rows([(2, raw)])
        revision = str(uuid4())
        batch = make_import_batch(actor, status=ImportStatus.PREVIEWED, summary={
            "plan": event.strategic_plan_id, "period": period.pk, "preview_key": revision,
        })
        make_import_row(batch, row_number=2, raw=raw, parsed=row.parsed, action=row.action)
        ReportWorkflow(actor).save_draft(report, actual_value=31, executor_comment="Новые данные")
        ImportCommitter(SimpleNamespace(user=actor, META={}, headers={})).commit(batch, apply_statuses=False, preview_key=revision)
        report.refresh_from_db()
        self.assertEqual((report.actual_value, report.executor_comment), (Decimal("20"), "Из файла"))

    def test_export_combines_pre_submit_report_and_new_evidence(self):
        event = make_event()
        period = make_period()
        report = make_report(event, period)
        from django.db.models.query import QuerySet
        old_fetch = QuerySet._fetch_all
        calls = 0

        def fetch(query):
            nonlocal calls
            if query.model is not EventReport or not query._prefetch_related_lookups or query._result_cache is not None:
                return old_fetch(query)
            calls += 1
            query._result_cache = list(query._iterable_class(query))
            workflow = ReportWorkflow(event.created_by, mail=False)
            workflow.save_draft(report, actual_binary=True)
            stored = AttachmentStorage.store(report, SimpleUploadedFile(
                "probe.pdf", b"%PDF-1.4\n", content_type="application/pdf"
            ), event.created_by)
            try:
                workflow.submit(report)
                query._prefetch_related_objects()
            finally:
                self.addCleanup((settings.STORAGE_PRIVATE_ROOT / stored.path).unlink, missing_ok=True)

        with patch.object(QuerySet, "_fetch_all", fetch):
            exported = ExportData(event.created_by, {"start": "2026-01-01", "end": "2026-12-31"})
        self.assertEqual(calls, 1)
        self.assertEqual(exported.results[0].report.state, "draft")
        self.assertEqual(len(list(exported.evidence())), 1)
        report.refresh_from_db()
        self.assertEqual(report.state, "submitted")

    def test_closed_period_rekey_relabels_report(self):
        period = make_period(closed_at=timezone.now())
        report = make_report(period=period)
        form = PeriodForm({"year": "2027", "half": "2", "submission_opens_on": "2027-11-01",
                           "submission_deadline": "2027-11-30"}, instance=period)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.assertEqual(report.reporting_period_id, period.pk)
        self.assertEqual(report.reporting_period.starts_on, date(2027, 10, 1))

    def test_duplicate_chat_posts_and_weekly_digest_runs(self):
        event = make_event()
        official = make_user(role=Role.OFFICIAL)
        make_assignee(event, official)
        make_period()
        post_message(event, official, "Один запрос")
        post_message(event, official, "Один запрос")
        self.assertEqual(event.messages.filter(user=official).count(), 2)
        digest = WeeklyDigest(today=date(2026, 9, 21))
        digest.run()
        digest.run()
        self.assertEqual(official.notifications.filter(kind=WEEKLY_DIGEST).count(), 2)

    def test_retention_rolls_back_rows_after_unlink(self):
        exports = [make_export(status="done", path="") for _ in range(2)]
        for export in exports:
            export.path = f"exports/{export.user_id}/retention-{export.pk}.xlsx"
            export.save(update_fields=["path"])
        destination = settings.STORAGE_PRIVATE_ROOT / exports[0].path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"report")
        self.addCleanup(destination.unlink, missing_ok=True)
        blocked = settings.STORAGE_PRIVATE_ROOT / exports[1].path
        blocked.mkdir(parents=True, exist_ok=True)
        self.addCleanup(blocked.rmdir)
        with self.assertRaises(OSError):
            delete_batches(Export.objects.filter(pk__in=[item.pk for item in exports]),
                           before_delete=artifact_remover("exports"))
        self.assertTrue(Export.objects.filter(pk=exports[0].pk).exists())
        self.assertFalse(destination.exists())

    def test_attachment_file_outlives_outer_rollback(self):
        event = make_event()
        report = make_report(event)
        with self.assertRaises(RuntimeError), transaction.atomic():
            stored = AttachmentStorage.store(report, SimpleUploadedFile(
                "rollback.pdf", b"%PDF-1.4\n", content_type="application/pdf"
            ), event.created_by)
            raise RuntimeError()
        destination = settings.STORAGE_PRIVATE_ROOT / stored.path
        self.addCleanup(destination.unlink, missing_ok=True)
        self.assertFalse(Attachment.objects.filter(pk=stored.pk).exists())
        self.assertTrue(destination.is_file())

    def test_precision_and_implicit_formatted_percentage(self):
        event = make_event(target_type=TargetType.AMOUNT)
        report = make_report(event)
        form = ReportDraftForm({"actual_value": "12345678901234,56"}, report=report)
        self.assertFalse(form.is_valid())
        self.assertRaises(ValidationError, ReportWorkflow(event.created_by).save_draft,
                          report, actual_value=Decimal("12345678901234.56"))
        raw = {"target": "0.75", "_excel_percent": ["target"]}
        self.assertEqual(decimal_text(raw, "target", import_unit(raw, None)), "0.75")

    def test_failed_export_cleanup_leaves_running_export(self):
        from apps.core.jobs import enqueue, run_job
        from apps.exports.jobs import GenerateExportJob

        export = make_export(filters={"start": "2026-01-01", "end": "2026-12-31"})
        job = enqueue("generate_export", {"export_id": export.pk}, eager=False)
        with patch.object(GenerateExportJob, "_remove_workspace", side_effect=OSError("cannot remove workspace")):
            run_job(job.pk)
        export.refresh_from_db()
        job.refresh_from_db()
        self.addCleanup(GenerateExportJob._remove_workspace, GenerateExportJob._paths(export)[1])
        self.assertEqual((job.status, export.status), ("failed", "running"))
