from datetime import timedelta
from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.core.enums import JobStatus, Role
from apps.core.jobs import MAX_ATTEMPTS, run_job
from apps.core.tests.factories import make_export, make_job, make_user
from apps.notifications.services import notify


@override_settings(JOBS_EAGER=False)
class JobRecoveryTests(TestCase):
    def run_worker(self):
        call_command("run_worker", once=True, stdout=StringIO())

    def test_expired_mail_claim_is_recovered_but_live_claim_is_held(self):
        user = make_user()
        with self.captureOnCommitCallbacks(execute=True):
            notify([user], "DeadlineReminder", None, "Срок завтра.", mail=True, mandatory=True)
        job = user.notifications.get().mail_job
        with patch("apps.core.jobs.dispatch", side_effect=SystemExit):
            with self.assertRaises(SystemExit):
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
        with self.captureOnCommitCallbacks(execute=True):
            notify([user], "WeeklyDigest", None, "Необязательное письмо.", mail=True)
            notify([user], "DeadlineReminder", None, "Обязательное письмо.", mail=True, mandatory=True)
        user.mail_optional = False
        user.save(update_fields=["mail_optional"])
        self.run_worker()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Обязательное письмо.", mail.outbox[0].body)
