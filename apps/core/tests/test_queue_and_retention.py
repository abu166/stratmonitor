import json
from datetime import timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.core.enums import ImportStatus, JobStatus
from apps.core.jobs import MAX_ATTEMPTS, Job, run_job
from apps.core.operational_logging import StructuredFormatter
from apps.core.tests.factories import (
    make_attachment, make_audit, make_export, make_import_batch, make_import_row, make_job,
    make_notification, make_notification_log, make_period, make_report, make_user,
)
from apps.imports.models import ImportRow
from apps.notifications.models import Notification
from apps.notifications.services import enqueue_pending_mail, notify


class QueueStatusTests(TestCase):
    def test_reports_due_depth_oldest_expired_and_recent_terminal_failures(self):
        now = timezone.now()
        make_job(run_after=now + timedelta(hours=1))
        make_job(status=JobStatus.RUNNING, locked_until=now + timedelta(hours=1))
        make_job(status=JobStatus.FAILED, finished_at=now - timedelta(days=2))
        good = StringIO()
        call_command("queue_status", json=True, stdout=good)
        self.assertEqual(json.loads(good.getvalue()), {
            "due_depth": 0, "oldest_due": None, "oldest_due_age_seconds": None,
            "expired_leases": 0, "failed_last_24h": 0, "healthy": True,
        })
        oldest = now - timedelta(minutes=6)
        make_job(run_after=oldest)
        make_job(run_after=now)
        make_job(status=JobStatus.RUNNING, locked_until=now - timedelta(seconds=1))
        make_job(status=JobStatus.FAILED, finished_at=now)
        bad = StringIO()
        with self.assertRaises(CommandError):
            call_command("queue_status", json=True, stdout=bad)
        result = json.loads(bad.getvalue())
        self.assertEqual((result["due_depth"], result["oldest_due"]), (2, oldest.isoformat()))
        self.assertEqual((result["expired_leases"], result["failed_last_24h"], result["healthy"]), (1, 1, False))
        self.assertGreaterEqual(result["oldest_due_age_seconds"], 360)

    def test_due_depth_and_age_independently_trigger_nonzero_exit(self):
        make_job(run_after=timezone.now() - timedelta(seconds=15))
        for limits in ({"queue_max_due": 0}, {"queue_max_wait_seconds": 1}):
            with self.settings(STRATMONITOR=settings.STRATMONITOR | limits):
                output = StringIO()
                with self.assertRaises(CommandError):
                    call_command("queue_status", stdout=output)
                self.assertIn("Самое раннее задание", output.getvalue())


@override_settings(JOBS_EAGER=False, PUBLIC_BASE_URL="https://monitor.example.kz")
class MailLoggingTests(TestCase):
    def test_optional_mail_links_to_preferences_in_both_parts(self):
        user = make_user(mail_optional=True)
        with self.captureOnCommitCallbacks(execute=True):
            notify([user], "Optional", None, "Необязательное уведомление.", mail=True)
            notify([user], "Mandatory", None, "Обязательное уведомление.", mail=True, mandatory=True)
        for job in Job.objects.order_by("pk"):
            run_job(job.pk)
            job.refresh_from_db()
            self.assertEqual(job.status, JobStatus.DONE)
            self.assertIsNotNone(job.finished_at)
        optional, mandatory = mail.outbox
        link = "https://monitor.example.kz/accounts/profile/"
        for part in (optional.body, optional.alternatives[0].content):
            self.assertIn("Настроить уведомления", part)
            self.assertIn(link, part)
        for part in (mandatory.body, mandatory.alternatives[0].content):
            self.assertNotIn(link, part)

    def test_retries_and_terminal_mail_errors_are_sanitized_at_error_level(self):
        user = make_user()
        with self.captureOnCommitCallbacks(execute=True):
            notify([user], "Mandatory", None, "Уведомление.", mail=True, mandatory=True)
        notification = Notification.objects.get(user=user)
        job = notification.mail_job
        with patch("apps.notifications.services.send_mail", side_effect=ValueError("password=secret")):
            for attempt in range(MAX_ATTEMPTS):
                with self.assertLogs("apps.core.jobs", level="ERROR") as captured:
                    run_job(job.pk)
                job.refresh_from_db()
                line = StructuredFormatter().format(captured.records[0])
                log = json.loads(line)
                self.assertEqual((log["job_id"], log["kind"], log["level"]), (job.pk, "send_mail", "ERROR"))
                self.assertGreaterEqual(log["duration_ms"], 0)
                self.assertNotIn("secret", line)
                self.assertEqual(job.error, "mail_delivery_failed")
                if attempt < MAX_ATTEMPTS - 1:
                    self.assertEqual(log["outcome"], "retry")
                    self.assertIsNone(job.finished_at)
                    Job.objects.filter(pk=job.pk).update(run_after=timezone.now())
        self.assertEqual((job.status, log["outcome"]), (JobStatus.FAILED, "failed"))
        self.assertIsNotNone(job.finished_at)
        notification.refresh_from_db()
        self.assertIsNone(notification.mail_mandatory)


class RetentionTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=self.root, JOBS_EAGER=False))
        self.now = timezone.now()
        self.old = self.now - timedelta(days=400)
        self.user = make_user()

    def artifact(self, folder, filename):
        relative = f"{folder}/{self.user.pk}/{filename}"
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture")
        return relative

    @staticmethod
    def exists(record):
        return record.__class__.objects.filter(pk=record.pk).exists()

    def test_dry_run_and_batched_retention_preserve_outstanding_and_protected_data(self):
        export = make_export(self.user, status=JobStatus.DONE, finished_at=self.old,
                             path=self.artifact("exports", "expired.xlsx"))
        legacy_export = make_export(self.user, status=JobStatus.FAILED)
        type(legacy_export).objects.filter(pk=legacy_export.pk).update(updated_at=self.old)
        running = make_export(self.user, status=JobStatus.RUNNING, path=self.artifact("exports", "running.xlsx"))
        batch = make_import_batch(self.user, status=ImportStatus.COMMITTED, path=self.artifact("imports", "expired.xlsx"))
        make_import_row(batch)
        type(batch).objects.filter(pk=batch.pk).update(updated_at=self.old)
        draft = make_import_batch(self.user, status=ImportStatus.PREVIEWED, path=self.artifact("imports", "draft.xlsx"))
        type(draft).objects.filter(pk=draft.pk).update(updated_at=self.old)
        read = make_notification(self.user, read_at=self.old)
        unread = make_notification(self.user)
        old_job = make_job(status=JobStatus.FAILED, finished_at=self.old)
        active_job = make_job(run_after=self.old)
        linked = make_notification(self.user, mail_job=old_job, mail_mandatory=True)
        report = make_report(period=make_period(closed_at=self.old))
        attachment = make_attachment(report)
        audit = make_audit()
        closed_log = make_notification_log(self.user, report, sent_on=self.old.date())
        legacy_log = make_notification_log(self.user, report, kind="legacy", sent_on=self.old.date())
        active_log = make_notification_log(self.user, make_report(period=make_period(year=2025)),
                                           sent_on=self.old.date())
        output = StringIO()
        call_command("cleanup_data", dry_run=True, stdout=output)
        self.assertIn("Выгрузки: 2", output.getvalue())
        self.assertTrue(self.exists(export))
        self.assertTrue((self.root / export.path).is_file())
        with patch("apps.core.retention.BATCH_SIZE", 1), self.captureOnCommitCallbacks(execute=True):
            call_command("cleanup_data", stdout=StringIO())
        for row in (export, legacy_export, batch, read, old_job, legacy_log):
            self.assertFalse(self.exists(row))
        for row in (running, draft, unread, linked, active_job, report, attachment, audit, active_log, closed_log):
            self.assertTrue(self.exists(row))
        for row in (export, batch):
            self.assertFalse((self.root / row.path).exists())
        self.assertFalse(ImportRow.objects.exists())
        linked.refresh_from_db()
        self.assertIsNone(linked.mail_job)
        self.assertIsNone(linked.mail_mandatory)
        enqueue_pending_mail()
        self.assertEqual(Job.objects.count(), 1)

    def test_retention_can_be_disabled_and_cannot_delete_evidence_path(self):
        evidence = self.artifact("attachments", "preserve.pdf")
        export = make_export(self.user, status=JobStatus.DONE, finished_at=self.old, path=evidence)
        retention = settings.STRATMONITOR["retention_days"] | {"exports": 0}
        with self.settings(STRATMONITOR=settings.STRATMONITOR | {"retention_days": retention}):
            call_command("cleanup_data", stdout=StringIO())
        with self.assertRaises(CommandError):
            call_command("cleanup_data", stdout=StringIO())
        self.assertTrue(self.exists(export))
        self.assertTrue((self.root / evidence).is_file())
