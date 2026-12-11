from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from re import IGNORECASE, search
from unicodedata import category
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as CompressionError

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.audit.services import AuditLogger
from apps.core.authz import authorize
from apps.core.enums import AuditAction
from apps.core.private_files import open_private, private_directory, remove_artifact
from apps.core.locking import for_update, lock_event_actor
from apps.core.revisions import check_revision
from apps.core.system_settings import current_settings

from .compound import CompoundFile
from .models import Attachment
from .permissions import can_delete_attachment, can_edit_report, can_view_attachment
from .workflow import lock_report

MIME = {
    "pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
    "doc": "application/msword", "xls": "application/vnd.ms-excel",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
OFFICE_PARTS = {
    "docx": ("word/document.xml", "wordprocessingml", "document", "document", "body"),
    "xlsx": ("xl/workbook.xml", "spreadsheetml", "sheet", "workbook", "sheets"),
}
CONTENT_TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
MAX_XML_BYTES = 64 * 1024**2


def safe_filename(name):
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(char for char in name if not category(char).startswith("C")).strip(" .")[:255]


def read_xml(archive, part, limit):
    info = archive.getinfo(part)
    if info.file_size > limit or info.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
        raise ValueError
    with archive.open(info) as source:
        raw = source.read(limit + 1)
    if len(raw) > limit or search(rb"<!\s*(DOCTYPE|ENTITY)\b", raw.replace(b"\0", b""), flags=IGNORECASE):
        raise ValueError
    return ElementTree.fromstring(raw)


def matches_ooxml(upload, extension):
    part, schema, content_type, element, required_child = OFFICE_PARTS[extension]
    other_part = OFFICE_PARTS["xlsx" if extension == "docx" else "docx"][0]
    with ZipFile(upload) as archive:
        names = archive.namelist()
        folded = [name.casefold() for name in names]
        if len(set(folded)) != len(names) or other_part in folded:
            return False
        if any("vbaproject" in name or "vbadata" in name for name in folded):
            return False
        types = read_xml(archive, "[Content_Types].xml", 1024**2)
        if types.tag != CONTENT_TYPES + "Types":
            return False
        expected_type = f"application/vnd.openxmlformats-officedocument.{schema}.{content_type}.main+xml"
        main_types = []
        for node in types:
            mime = node.get("ContentType", "").casefold()
            if "macro" in mime or "vba" in mime:
                return False
            if node.tag == CONTENT_TYPES + "Override" and node.get("PartName") == "/" + part:
                main_types.append(mime)
        if main_types != [expected_type]:
            return False
        root = read_xml(archive, part, MAX_XML_BYTES)
        namespaces = (
            f"{{http://schemas.openxmlformats.org/{schema}/2006/main}}",
            f"{{http://purl.oclc.org/ooxml/{schema}/main}}",
        )
        return any(
            root.tag == namespace + element and root.find(namespace + required_child) is not None
            for namespace in namespaces
        )


def detect_mime(upload, extension):
    upload.seek(0)
    try:
        if extension in {"docx", "xlsx"}:
            valid = matches_ooxml(upload, extension)
        elif extension in {"doc", "xls"}:
            valid = CompoundFile(upload.read()).office_stream(extension)
        else:
            signatures = {
                "pdf": b"%PDF-", "png": b"\x89PNG\r\n\x1a\n", "jpg": b"\xff\xd8\xff", "jpeg": b"\xff\xd8\xff",
            }
            valid = upload.read(8).startswith(signatures[extension])
    except (BadZipFile, ElementTree.ParseError, KeyError, ValueError, RuntimeError, OSError, NotImplementedError, CompressionError):
        valid = False
    finally:
        upload.seek(0)
    if not valid:
        raise ValidationError(_("Содержимое файла не соответствует формату или файл содержит макросы."))
    return MIME[extension]


@dataclass(frozen=True)
class ValidatedUpload:
    file: object
    name: str
    extension: str
    mime: str
    size: int


class AttachmentStorage:
    @staticmethod
    def validate(upload, *, allowed_extensions=None, max_mb=None):
        limit = max_mb if max_mb is not None else settings.STRATMONITOR["max_upload_mb"]
        if not 0 < upload.size <= limit * 1024**2:
            raise ValidationError(_("Загрузите непустой файл размером до %(limit)s МБ.") % {"limit": limit})
        name = safe_filename(upload.name)
        extension = Path(name).suffix.lower().lstrip(".")
        extensions = settings.STRATMONITOR["allowed_extensions"] if allowed_extensions is None else allowed_extensions
        if extension not in extensions or extension not in MIME:
            raise ValidationError(_("Файлы с таким расширением не разрешены."))
        mime = detect_mime(upload, extension)
        declared = (upload.content_type or "").split(";", 1)[0].strip().lower()
        accepted = {"", mime, "application/octet-stream"}
        if extension in OFFICE_PARTS:
            accepted.add("application/zip")
        if extension in {"doc", "xls"}:
            accepted.add("application/x-ole-storage")
        if declared not in accepted:
            raise ValidationError(_("Тип файла не соответствует его содержимому."))
        return ValidatedUpload(upload, name, extension, mime, upload.size)

    @staticmethod
    @contextmanager
    def cleanup_on_error():
        paths = []
        try:
            yield paths
        except Exception:
            for path in paths:
                relative = path.relative_to(settings.STORAGE_PRIVATE_ROOT)
                remove_artifact(relative, relative.parent)
            raise

    @classmethod
    def store(cls, report, upload, actor, *, request=None):
        validated = cls.validate(upload)
        with cls.cleanup_on_error() as paths, transaction.atomic():
            return cls.store_many(report, [validated], actor, paths=paths, request=request)[0]

    @classmethod
    @transaction.atomic
    def store_many(cls, report, uploads, actor, *, paths, request=None):
        report = lock_report(report)
        actor = lock_event_actor(actor, report.event)[actor.pk]
        authorize(actor, can_edit_report, report)
        limit = current_settings().max_upload_mb
        attachments = []
        for upload in uploads:
            if upload.size > limit * 1024**2:
                raise ValidationError(_("Загрузите непустой файл размером до %(limit)s МБ.") % {"limit": limit})
            attachments.append(cls._store(report, upload, actor, paths, request))
        if attachments:
            report.save(update_fields=["updated_at"])
        return attachments

    @staticmethod
    def _store(report, upload, actor, paths, request):
        previous = report.attachments.filter(original_name=upload.name).order_by("-version").first()
        relative = Path("attachments") / str(report.pk) / f"{uuid4()}.{upload.extension}"
        path = settings.STORAGE_PRIVATE_ROOT / relative
        private_directory(path.parent)
        digest = sha256()
        size = 0
        with open_private(path) as output:
            paths.append(path)
            for chunk in upload.file.chunks():
                size += len(chunk)
                if size > upload.size:
                    raise ValidationError(_("Размер файла изменился при загрузке."))
                digest.update(chunk)
                output.write(chunk)
        if size != upload.size:
            raise ValidationError(_("Размер файла изменился при загрузке."))
        attachment = Attachment.objects.create(
            event_report=report, original_name=upload.name, path=relative.as_posix(),
            mime=upload.mime, sha256=digest.hexdigest(), size=size,
            previous=previous, version=previous.version + 1 if previous else 1, uploaded_by=actor,
        )
        AuditLogger.record(AuditAction.FILE_UPLOADED, attachment, actor=actor, request=request, changes={
            "event_id": report.event_id, "name": attachment.original_name, "version": attachment.version,
        })
        return attachment

    @staticmethod
    def open(attachment):
        """Open private evidence after the caller has scoped and authorized the record."""
        root = settings.STORAGE_PRIVATE_ROOT.resolve()
        path = (root / attachment.path).resolve()
        if not path.is_relative_to(root / "attachments" / str(attachment.event_report_id)):
            raise Http404
        try:
            return path.open("rb")
        except (FileNotFoundError, IsADirectoryError) as error:
            raise Http404 from error

    @classmethod
    def download(cls, attachment, actor):
        authorize(actor, can_view_attachment, attachment)
        response = FileResponse(
            cls.open(attachment), as_attachment=True, filename=safe_filename(attachment.original_name),
            content_type=attachment.mime,
        )
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response

    @staticmethod
    @transaction.atomic
    def delete(attachment, actor, *, request=None, expected_revision=None):
        report = lock_report(attachment.event_report)
        attachment = get_object_or_404(for_update(report.attachments.all()), pk=attachment.pk)
        attachment.event_report = report
        actor = lock_event_actor(actor, report.event)[actor.pk]
        authorize(actor, can_delete_attachment, attachment)
        if expected_revision is not None:
            check_revision(report, expected_revision)
        attachment.deleted_at = timezone.now()
        attachment.save(update_fields=["deleted_at", "updated_at"])
        report.save(update_fields=["updated_at"])
        AuditLogger.record(AuditAction.FILE_DELETED, attachment, actor=actor, request=request, changes={
            "event_id": report.event_id, "name": attachment.original_name, "version": attachment.version,
        })
