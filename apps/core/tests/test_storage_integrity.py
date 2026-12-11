import os
from datetime import timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.core.management import call_command
from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.core.enums import JobStatus
from apps.core.models import PrivateFileDeletion
from apps.core.private_files import DESCRIPTOR_CLEANUP
from apps.core.storage_maintenance import remove_orphan, retry_deletions
from apps.core.tests.factories import make_attachment, make_export
from apps.exports.jobs import GenerateExportJob


class StorageIntegrityTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=self.root))
        self.old = timezone.now() - timedelta(days=400)

    def write_file(self, relative, *, old=True):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"file")
        if old:
            os.utime(path, (self.old.timestamp(), self.old.timestamp()))
        return path

    def test_retention_rollback_preserves_file_and_success_commits_retry_record_first(self):
        export = make_export(status=JobStatus.DONE, finished_at=self.old)
        export.path = f"exports/{export.user_id}/old.xlsx"
        export.save(update_fields=["path"])
        path = self.write_file(export.path)
        with self.captureOnCommitCallbacks(execute=True) as callbacks, transaction.atomic():
            call_command("cleanup_data", stdout=StringIO())
            self.assertTrue(path.is_file())
            self.assertTrue(PrivateFileDeletion.objects.filter(path=export.path).exists())
            transaction.set_rollback(True)
        self.assertEqual(callbacks, [])
        self.assertTrue(path.is_file())
        self.assertTrue(type(export).objects.filter(pk=export.pk).exists())
        self.assertFalse(PrivateFileDeletion.objects.exists())

        with (
            patch("apps.core.storage_maintenance.remove_artifact", side_effect=OSError),
            self.assertLogs("apps.core.storage_maintenance", level="WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            call_command("cleanup_data", stdout=StringIO())
        self.assertFalse(type(export).objects.filter(pk=export.pk).exists())
        self.assertTrue(PrivateFileDeletion.objects.filter(path=export.path).exists())
        self.assertTrue(path.is_file())
        path.unlink()
        call_command("retry_file_deletions", stdout=StringIO())
        self.assertFalse(PrivateFileDeletion.objects.exists())
        call_command("retry_file_deletions", stdout=StringIO())

    def test_storage_reconciliation_defaults_to_report_and_keeps_young_referenced_and_missing_rows(self):
        attachment = make_attachment()
        missing = make_attachment(attachment.event_report, original_name="Отсутствующий.pdf")
        referenced = self.write_file(attachment.path)
        orphan = self.write_file("imports/1/old.xlsx")
        young = self.write_file("attachments/1/new.pdf", old=False)

        output = StringIO()
        call_command("reconcile_storage", stdout=output)
        self.assertIn("Файл без записи в базе данных: imports/1/old.xlsx", output.getvalue())
        self.assertIn(f"Файл документа {missing.pk} отсутствует: {missing.path}", output.getvalue())
        self.assertTrue(orphan.is_file())
        call_command("reconcile_storage", delete_orphans=True, stdout=StringIO())
        self.assertFalse(orphan.exists())
        self.assertTrue(young.is_file())
        self.assertTrue(referenced.is_file())
        missing.refresh_from_db()

    @skipUnless(DESCRIPTOR_CLEANUP, "Requires descriptor-relative cleanup")
    def test_cleanup_rejects_symlinked_storage_root_and_export_parent(self):
        base = self.root
        outside = self.write_file("outside/exports/1/file.xlsx")
        outside_workspace = self.write_file("outside/exports/1/file.xlsx.work/report.xlsx")
        root = base / "storage" / "private"
        root.parent.mkdir()
        root.symlink_to(base / "outside", target_is_directory=True)
        relative = "exports/1/file.xlsx"
        task = PrivateFileDeletion.objects.create(path=relative, directory="exports/1")
        with self.settings(STORAGE_PRIVATE_ROOT=root):
            with self.assertLogs("apps.core.storage_maintenance", level="WARNING"):
                self.assertEqual(retry_deletions([task.pk]), (0, 1))
            self.assertTrue(PrivateFileDeletion.objects.filter(pk=task.pk).exists())
            self.assertEqual(outside.read_bytes(), b"file")
            root.unlink()
            root.mkdir()
            (root / "exports").symlink_to(base / "outside" / "exports", target_is_directory=True)
            artifact = root / relative
            workspace = artifact.with_name("file.xlsx.work")
            with (
                self.assertLogs("apps.exports.jobs", level="WARNING") as logs,
                self.captureOnCommitCallbacks(execute=True),
            ):
                GenerateExportJob.cleanup_after_commit(1, artifact, workspace, discard_output=True)
            self.assertEqual(len(logs.records), 2)
            self.assertEqual(outside.read_bytes(), b"file")
            self.assertEqual(outside_workspace.read_bytes(), b"file")

    @skipUnless(DESCRIPTOR_CLEANUP, "Requires descriptor-relative cleanup")
    def test_orphan_check_and_unlink_use_the_same_parent_descriptor(self):
        orphan = self.write_file("imports/1/orphan.xlsx")
        backup = orphan.parent.with_name("moved")
        external = self.write_file("outside/orphan.xlsx")
        stat = os.stat
        swapped = []

        def replace_parent_after_stat(path, *args, **kwargs):
            result = stat(path, *args, **kwargs)
            if path == orphan.name and kwargs.get("dir_fd") is not None and not swapped:
                orphan.parent.rename(backup)
                orphan.parent.symlink_to(external.parent, target_is_directory=True)
                swapped.append(True)
            return result

        with patch("apps.core.private_files.os.stat", side_effect=replace_parent_after_stat):
            self.assertTrue(remove_orphan("imports/1/orphan.xlsx"))
        self.assertTrue(swapped)
        self.assertFalse((backup / orphan.name).exists())
        self.assertEqual(external.read_bytes(), b"file")
