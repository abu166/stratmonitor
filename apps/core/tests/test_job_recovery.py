from datetime import timedelta
from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.tests.form_client import FormClient
from apps.core.enums import JobStatus, Role
from apps.core.jobs import Job, MAX_ATTEMPTS, run_job
from apps.core.tests.factories import make_export, make_job, make_user
from apps.exports.jobs import GenerateExportJob
from apps.exports.models import Export
from apps.notifications.services import notify


@override_settings(JOBS_EAGER=False)
class JobRecoveryTests(TransactionTestCase):
    client_class = FormClient

    def run_worker(self):
        call_command("run_worker", once=True, stdout=StringIO())
        self.assertTrue(connection.get_autocommit())
        Job.objects.count()

    def test_named_workers_only_claim_jobs_in_their_own_queue(self):
        mail = make_job(name="send_mail")
        exports = make_job(name="generate_export")
        imports = make_job(name="build_import_preview")
        with patch("apps.core.jobs.dispatch", return_value=None):
            for queue, job, pending in (("mail", mail, (exports, imports)), ("exports", exports, (imports,)),
                                        ("imports", imports, ())):
                with self.subTest(queue=queue):
                    call_command("run_worker", queue=queue, once=True, stdout=StringIO())
                    job.refresh_from_db()
                    self.assertEqual(job.status, JobStatus.DONE)
                    for other in pending:
                        other.refresh_from_db()
                        self.assertEqual((other.status, other.attempts), (JobStatus.QUEUED, 0))

    def test_expired_mail_claim_is_recovered_but_live_claim_is_held(self):
        user = make_user()
        notify([user], "DeadlineReminder", None, "Срок завтра.", mail=True, mandatory=True)
        job = user.notifications.get().mail_job
        with patch("apps.core.jobs.dispatch", side_effect=SystemExit), self.assertRaises(SystemExit):
            run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts), (JobStatus.RUNNING, 1))
        self.assertGreater(job.locked_until, timezone.now())
        self.run_worker()
        self.assertFalse(mail.outbox)
        job.locked_until = timezone.now() - timedelta(seconds=1)
        job.save(update_fields=["locked_until"])
        self.run_worker()
        self.run_worker()
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts, job.locked_until), (JobStatus.DONE, 2, None))
        self.assertEqual([message.to for message in mail.outbox], [[user.email]])

    def test_export_recovery_retries_or_fails_both_records(self):
        with self.settings(STORAGE_PRIVATE_ROOT=Path(self.enterContext(TemporaryDirectory()))):
            for attempts, expected in ((1, JobStatus.DONE), (MAX_ATTEMPTS, JobStatus.FAILED)):
                with self.subTest(attempts=attempts):
                    export = make_export(make_user(role=Role.DSK), status=JobStatus.RUNNING,
                                         filters={"start": "2026-01-01", "end": "2026-12-31"})
                    job = make_job(name="generate_export", payload={"export_id": export.pk},
                                   status=JobStatus.RUNNING, attempts=attempts)
                    self.run_worker()
                    export.refresh_from_db()
                    job.refresh_from_db()
                    self.assertEqual((job.status, export.status), (expected, expected))
                    self.assertEqual(job.attempts, min(attempts + 1, MAX_ATTEMPTS))
                    self.assertIsNotNone(export.finished_at)

    def test_optional_opt_out_is_rechecked_at_delivery_and_mandatory_still_sends(self):
        user = make_user()
        notify([user], "WeeklyDigest", None, "Необязательное письмо.", mail=True)
        notify([user], "DeadlineReminder", None, "Обязательное письмо.", mail=True, mandatory=True)
        user.mail_optional = False
        user.save(update_fields=["mail_optional"])
        self.run_worker()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Обязательное письмо.", mail.outbox[0].body)

    def test_export_job_rechecks_access_after_request_commits(self):
        user = make_user(role=Role.DSK)
        self.client.force_login(user)
        response = self.client.post(reverse("exports"), {
            "format": "xlsx", "start": "2026-09-30", "end": "2026-10-01",
        })
        export = Export.objects.get(user=user)
        self.assertRedirects(response, reverse("exports", query={"queued": export.pk}))
        self.assertEqual(export.status, JobStatus.QUEUED)
        user.role = Role.ADMIN
        user.save(update_fields=["role"])
        self.run_worker()
        export.refresh_from_db()
        self.assertEqual((export.status, export.path), (JobStatus.FAILED, ""))

    def test_export_attempt_is_persisted_before_build_and_cleaned_after_worker_exit(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=root))
        export = make_export(filters={"start": "2026-01-01", "end": "2026-12-31"})
        job = make_job(name="generate_export", payload={"export_id": export.pk})
        original_save = Export.save

        def stop_after_publish(instance, *args, **kwargs):
            if instance.status == JobStatus.DONE:
                self.assertTrue((root / instance.path).is_file())
                raise SystemExit
            return original_save(instance, *args, **kwargs)

        with patch.object(Export, "save", stop_after_publish), self.assertRaises(SystemExit):
            run_job(job.pk)
        export.refresh_from_db()
        self.assertEqual(export.status, JobStatus.RUNNING)
        orphan = root / export.path
        self.assertTrue(orphan.is_file())
        workspace = orphan.with_name(f"{orphan.name}.work")
        self.assertTrue(workspace.is_dir())
        (workspace / "partial.xlsx").write_bytes(b"partial")
        Job.objects.filter(pk=job.pk).update(locked_until=timezone.now())
        self.run_worker()
        export.refresh_from_db()
        self.assertEqual(export.status, JobStatus.DONE)
        self.assertNotEqual(root / export.path, orphan)
        self.assertEqual(list(orphan.parent.iterdir()), [root / export.path])

    def test_reclaimed_export_attempt_cannot_publish_after_recovery(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=root))
        export = make_export(filters={"start": "2026-01-01", "end": "2026-12-31"})
        job = make_job(name="generate_export", payload={"export_id": export.pk})
        generate = GenerateExportJob._generate
        stale_outputs, winning_states = [], []

        def reclaim_during_build(attempt, output):
            generate(attempt, output)
            self.assertTrue(output.is_file())
            stale_outputs.append(output)
            self.assertEqual(Export.objects.get(pk=attempt.pk).path, attempt.path)
            Job.objects.filter(pk=job.pk).update(locked_until=timezone.now())
            with patch.object(GenerateExportJob, "_generate", generate):
                self.run_worker()
            winner = Export.objects.get(pk=attempt.pk)
            winning_states.append((winner.path, winner.sources_recorded, winner.finished_at,
                                   (root / winner.path).read_bytes(), Job.objects.get(pk=job.pk).finished_at))

        with patch.object(GenerateExportJob, "_generate", side_effect=reclaim_during_build):
            run_job(job.pk)
        export.refresh_from_db()
        job.refresh_from_db()
        self.assertEqual((export.status, job.status, job.attempts), (JobStatus.DONE, JobStatus.DONE, 2))
        self.assertEqual(list((root / export.path).parent.iterdir()), [root / export.path])
        stale, = stale_outputs
        self.assertFalse(stale.parent.exists())
        self.assertEqual((export.path, export.sources_recorded, export.finished_at,
                          (root / export.path).read_bytes(), job.finished_at), winning_states[0])

    def test_export_and_job_are_terminal_before_failing_workspace_cleanup(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=root))
        for fail_build in (False, True):
            with self.subTest(fail_build=fail_build):
                export = make_export(filters={"start": "2026-01-01", "end": "2026-12-31"})
                job = make_job(name="generate_export", payload={"export_id": export.pk})
                expected = JobStatus.FAILED if fail_build else JobStatus.DONE

                def failing_cleanup(_workspace, _directory, *, export=export, job=job, expected=expected):
                    self.assertFalse(connection.in_atomic_block)
                    export.refresh_from_db()
                    job.refresh_from_db()
                    self.assertEqual((export.status, job.status), (expected, expected))
                    raise OSError("workspace is busy")

                with patch("apps.exports.jobs.remove_workspace", side_effect=failing_cleanup) as cleanup:
                    if fail_build:
                        with patch.object(GenerateExportJob, "_generate", side_effect=OSError):
                            run_job(job.pk)
                    else:
                        run_job(job.pk)
                cleanup.assert_called_once()
                self.assertEqual((export.status, job.status), (expected, expected))
                if not fail_build:
                    self.assertTrue((root / export.path).is_file())

    def test_mail_backend_exception_retries_with_backoff_then_delivers_or_exhausts(self):
        from datetime import UTC, datetime

        from django.core.mail.backends.locmem import EmailBackend

        start = datetime(2026, 12, 31, 19, tzinfo=UTC)
        send = EmailBackend.send_messages
        for failing_attempts in (2, MAX_ATTEMPTS):
            with self.subTest(failing_attempts=failing_attempts):
                user = make_user()
                notify([user], "DeadlineReminder", None, "Срок сегодня.", mail=True, mandatory=True)
                notification = user.notifications.get()
                job = notification.mail_job
                Job.objects.filter(pk=job.pk).update(run_after=start)
                delivered_before = len(mail.outbox)
                attempts = []

                def send_or_raise(backend, messages, *, attempts=attempts, failing_attempts=failing_attempts):
                    attempts.append(timezone.now())
                    if len(attempts) <= failing_attempts:
                        raise OSError("temporary SMTP failure")
                    return send(backend, messages)

                with patch.object(EmailBackend, "send_messages", send_or_raise):
                    instant = start
                    for number in (1, 2, 3):
                        with patch("django.utils.timezone.now", return_value=instant):
                            run_job(job.pk)
                        job.refresh_from_db()
                        self.assertEqual(job.attempts, number)
                        if number < MAX_ATTEMPTS:
                            instant += timedelta(minutes=number)
                            self.assertEqual((job.status, job.run_after, job.error, job.finished_at),
                                             (JobStatus.QUEUED, instant, "mail_delivery_failed", None))
                            with patch("django.utils.timezone.now", return_value=instant - timedelta(microseconds=1)):
                                run_job(job.pk)
                            self.assertEqual(len(attempts), number)
                            self.assertEqual(len(mail.outbox), delivered_before)
                    with patch("django.utils.timezone.now", return_value=instant + timedelta(minutes=10)):
                        run_job(job.pk)
                succeeded = failing_attempts < MAX_ATTEMPTS
                self.assertEqual(attempts, [start, start + timedelta(minutes=1), start + timedelta(minutes=3)])
                self.assertEqual((job.status, job.finished_at, job.locked_until, job.error),
                                 (JobStatus.DONE if succeeded else JobStatus.FAILED, instant, None,
                                  "" if succeeded else "mail_delivery_failed"))
                notification.refresh_from_db()
                self.assertIsNone(notification.mail_mandatory)
                self.assertEqual([message.to for message in mail.outbox[delivered_before:]],
                                 [[user.email]] if succeeded else [])

    def test_mandatory_mail_discarded_if_recipient_is_deactivated_before_delivery(self):
        user = make_user()
        notify([user], "DeadlineReminder", None, "Обязательное письмо.", mail=True, mandatory=True)
        notification = user.notifications.get()
        job = notification.mail_job
        user.is_active = False
        user.save(update_fields=["is_active"])
        self.run_worker()
        job.refresh_from_db()
        notification.refresh_from_db()
        self.assertEqual((job.status, job.attempts, job.payload), (JobStatus.DONE, 1, {}))
        self.assertIsNone(notification.mail_mandatory)
        self.assertFalse(mail.outbox)
