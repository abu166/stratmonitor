from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import TestCase

from apps.core.enums import JobStatus
from apps.core.tests.factories import make_export, make_job


class TerminalExportMigrationTests(TestCase):
    def test_reconciles_terminal_and_unlinked_running_exports_but_preserves_live_jobs(self):
        reconcile = import_module("apps.exports.migrations.0005_reconcile_terminal_exports").reconcile_terminal_exports
        failed = make_export(status=JobStatus.RUNNING, path="exports/1/partial.xlsx")
        orphan = make_export(status=JobStatus.RUNNING)
        live = make_export(status=JobStatus.RUNNING)
        completed = make_export(status=JobStatus.DONE)
        make_job(name="generate_export", status=JobStatus.FAILED, payload={"export_id": failed.pk})
        make_job(name="generate_export", status=JobStatus.DONE, payload={})
        make_job(name="generate_export", status=JobStatus.RUNNING, payload={"export_id": live.pk})
        reconcile(apps, SimpleNamespace(connection=connection))
        for item in (failed, orphan):
            item.refresh_from_db()
            self.assertEqual((item.status, item.path), (JobStatus.FAILED, ""))
            self.assertIsNotNone(item.finished_at)
            self.assertIn("Запросите её повторно.", item.error)
        live.refresh_from_db()
        completed.refresh_from_db()
        self.assertEqual((live.status, completed.status), (JobStatus.RUNNING, JobStatus.DONE))
