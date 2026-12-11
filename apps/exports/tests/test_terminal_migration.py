from importlib import import_module
from types import SimpleNamespace

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from apps.core.enums import JobStatus
from apps.core.tests.factories import make_job, make_user


class TerminalExportMigrationTests(TransactionTestCase):
    def test_reconciles_terminal_and_unlinked_running_exports_but_preserves_live_jobs(self):
        reconcile = import_module("apps.exports.migrations.0005_reconcile_terminal_exports").reconcile_terminal_exports
        executor = MigrationExecutor(connection)
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(executor.loader.graph.leaf_nodes()))
        apps = executor.migrate([("exports", "0005_reconcile_terminal_exports")]).apps
        export = apps.get_model("exports", "Export")
        user = make_user()
        def create(status, **fields):
            return export.objects.create(user_id=user.pk, format="xlsx", status=status, **fields)

        failed = create(JobStatus.RUNNING, path="exports/1/partial.xlsx")
        orphan = create(JobStatus.RUNNING)
        live = create(JobStatus.RUNNING)
        completed = create(JobStatus.DONE)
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


    def test_source_backfill_keeps_missing_ids_and_distinguishes_empty_and_unknown_scope(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        apps = executor.migrate([("exports", "0005_reconcile_terminal_exports")]).apps
        export = apps.get_model("exports", "Export")
        user = make_user()
        known = export.objects.create(
            user_id=user.pk, format="xlsx", status=JobStatus.DONE,
            source_scope={"events": [101, 101], "attachments": [102]},
        )
        empty = export.objects.create(
            user_id=user.pk, format="xlsx", status=JobStatus.DONE,
            source_scope={"events": [], "attachments": []},
        )
        unknown = export.objects.create(user_id=user.pk, format="xlsx", status=JobStatus.DONE, source_scope={})
        current = MigrationExecutor(connection).migrate(latest).apps.get_model("exports", "Export")
        known, empty, unknown = (current.objects.get(pk=item.pk) for item in (known, empty, unknown))
        self.assertTrue(known.sources_recorded)
        self.assertEqual(list(known.event_sources.values_list("event_id", flat=True)), [101])
        self.assertEqual(list(known.attachment_sources.values_list("attachment_id", flat=True)), [102])
        self.assertTrue(empty.sources_recorded)
        self.assertFalse(empty.event_sources.exists())
        self.assertFalse(empty.attachment_sources.exists())
        self.assertFalse(unknown.sources_recorded)
