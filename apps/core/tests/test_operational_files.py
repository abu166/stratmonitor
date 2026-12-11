import os
from io import BytesIO
from pathlib import Path
from stat import S_IMODE
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook

from apps.core.tests.form_client import FormClient
from apps.core.enums import JobStatus, Role
from apps.core.tests.factories import make_current_period, make_event, make_user
from apps.exports.models import Export
from apps.imports.models import ImportBatch
from apps.reports.models import Attachment


def pdf(name="evidence.pdf", size=12):
    return SimpleUploadedFile(name, b"%PDF-1.4\n".ljust(size, b"x"), content_type="application/pdf")


class UploadAndPrivateModeTests(TestCase):
    client_class = FormClient

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "storage" / "private"
        self.enterContext(override_settings(STORAGE_PRIVATE_ROOT=self.root))
        self.user = make_user(role=Role.DSK)
        self.client.force_login(self.user)
        self.event = make_event(created_by=self.user)
        self.period = make_current_period()
        self.draft = reverse("plan:reports:draft", args=[self.event.pk, self.period.pk])

    @override_settings(DATA_UPLOAD_MAX_NUMBER_FILES=2)
    def test_count_is_global_and_hint_is_visible(self):
        card = reverse("plan:detail", args=[self.event.pk], query={"period": self.period.pk})
        self.assertContains(self.client.get(card), "до 2 файлов")
        self.assertContains(self.client.get(reverse("imports")), "до 2 файлов")
        response = self.client.post(self.draft, {"attachments": [pdf(), pdf()], "unused": pdf()})
        self.assertContains(response, "Превышен размер загрузки", status_code=413)
        self.assertFalse(Attachment.objects.exists())

    def test_total_stream_limit_and_total_body_limit_are_separate(self):
        config = settings.STRATMONITOR | {"upload_total_mb": 1}
        with self.settings(STRATMONITOR=config):
            response = self.client.post(self.draft, {"attachments": [pdf(size=600_000), pdf(size=600_000)]})
            self.assertContains(response, "общим размером до 1 МБ", status_code=413)
            self.assertFalse(Attachment.objects.exists())
            self.assertEqual(self.client.post(self.draft, {"attachments": pdf(size=1024**2)}).status_code, 302)
            response = self.client.post(self.draft, {"attachments": pdf(size=2 * 1024**2)})
            self.assertContains(response, "Превышен размер загрузки", status_code=413)
            self.assertEqual(Attachment.objects.count(), 1)

    def test_evidence_imports_and_all_export_formats_are_created_with_private_modes(self):
        workbook = Workbook()
        workbook.active.append(["Код", "Название", "Цель"])
        source = BytesIO()
        workbook.save(source)
        upload = SimpleUploadedFile("plan.xlsx", source.getvalue(),
                                    content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        previous_umask = os.umask(0)
        try:
            self.assertEqual(self.client.post(self.draft, {"attachments": pdf()}).status_code, 302)
            self.assertEqual(self.client.post(reverse("imports"), {"file": upload}).status_code, 302)
            for export_format in ("xlsx", "docx", "zip"):
                with self.captureOnCommitCallbacks(execute=True):
                    request = self.client.post(reverse("exports"), {
                        "format": export_format, "start": "2026-01-01", "end": "2026-12-31",
                    })
                    self.assertEqual(request.status_code, 302)
        finally:
            os.umask(previous_umask)
        self.assertEqual(Export.objects.filter(status=JobStatus.DONE).count(), 3)
        files = [Attachment.objects.get().path, ImportBatch.objects.get().path,
                 *Export.objects.values_list("path", flat=True)]
        for relative in files:
            with self.subTest(relative=relative):
                path = self.root / relative
                self.assertEqual(S_IMODE(path.stat().st_mode), 0o600)
                for parent in (path.parent, path.parent.parent, self.root):
                    self.assertEqual(S_IMODE(parent.stat().st_mode), 0o700)
