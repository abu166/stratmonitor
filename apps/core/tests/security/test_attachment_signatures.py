from io import BytesIO
from struct import pack, pack_into
from zipfile import ZipFile

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from docx import Document
from openpyxl import Workbook

from apps.reports.compound import END, FAT, FREE, SIGNATURE
from apps.reports.files import AttachmentStorage, MIME


def office_files():
    doc = Document()
    doc.add_paragraph("Протокол")
    workbook = Workbook()
    workbook.active.append(["Показатель", 1])
    for extension, resource in (("docx", doc), ("xlsx", workbook)):
        output = BytesIO()
        resource.save(output)
        yield extension, output.getvalue()


def rewrite_archive(data, changes):
    target = BytesIO()
    with ZipFile(BytesIO(data)) as source, ZipFile(target, "w") as output:
        for name in source.namelist():
            output.writestr(name, changes.pop(name, source.read(name)))
        for name, contents in changes.items():
            output.writestr(name, contents)
    return target.getvalue()


def legacy_office(stream_name, stream, *, table=False, extra_dir=None):
    header = bytearray(512)
    header[:8] = SIGNATURE
    pack_into("<5H", header, 24, 0x3E, 3, 0xFFFE, 9, 6)
    pack_into("<9I", header, 40, 0, 1, 1, 0, 4096, END, 0, END, 0)
    pack_into("<109I", header, 76, 0, *([FREE] * 108))
    entries = [FAT, END, *range(3, 10), END]
    if table:
        entries.extend([*range(11, 18), END])
    fat = pack("<128I", *entries, *([FREE] * (128 - len(entries))))
    directory = bytearray(512)

    def entry(index, name, kind, *, right=FREE, child=FREE, start=END, size=0):
        offset = index * 128
        name = (name + "\0").encode("utf-16-le")
        directory[offset:offset + len(name)] = name
        pack_into("<HBBIII", directory, offset + 64, len(name), kind, 1, FREE, right, child)
        pack_into("<IQ", directory, offset + 116, start, size)

    entry(0, "Root Entry", 5, child=1)
    entry(1, stream_name, 2, right=2 if table or extra_dir else FREE, start=2, size=4096)
    if table:
        entry(2, "0Table", 2, right=3 if extra_dir else FREE, start=10, size=4096)
    if extra_dir:
        entry(3 if table else 2, extra_dir, 1)
    payload = bytes(header) + fat + bytes(directory) + stream.ljust(4096, b"\0")
    return payload + bytes(4096) if table else payload


class AttachmentSignatureTests(SimpleTestCase):
    def validate(self, extension, data, mime=None):
        upload = SimpleUploadedFile(f"Приказ.{extension}", data, content_type=mime or MIME[extension])
        return AttachmentStorage.validate(upload)

    def test_supported_image_and_pdf_signatures_and_mime(self):
        for extension, signature in (("pdf", b"%PDF-1.4\n"), ("png", b"\x89PNG\r\n\x1a\n"),
                                     ("jpg", b"\xff\xd8\xff\xe0"), ("jpeg", b"\xff\xd8\xff\xe0")):
            with self.subTest(extension=extension):
                self.assertEqual(self.validate(extension, signature).mime, MIME[extension])
                with self.assertRaises(ValidationError):
                    self.validate(extension, signature, "text/plain")
                with self.assertRaises(ValidationError):
                    self.validate(extension, b"not an image or document")
        with (
            self.settings(STRATMONITOR={"max_upload_mb": 1, "allowed_extensions": ("pdf",)}),
            self.assertRaises(ValidationError),
        ):
            self.validate("pdf", b"%PDF-" + bytes(1024**2))

    def test_ooxml_checks_required_parts_type_macros_and_malformed_xml(self):
        for extension, data in office_files():
            with self.subTest(extension=extension):
                self.assertEqual(self.validate(extension, data).mime, MIME[extension])
                other = "xlsx" if extension == "docx" else "docx"
                with self.assertRaises(ValidationError):
                    self.validate(other, data)
                part = "word/document.xml" if extension == "docx" else "xl/workbook.xml"
                for changes in (
                    {"vbaProject.bin": b"synthetic"},
                    {"[Content_Types].xml": b"<Types>"},
                    {part: b"<invalid>"},
                    {part: b'<!DOCTYPE d [<!ENTITY test "data">]><d>&test;</d>'},
                ):
                    with self.assertRaises(ValidationError):
                        self.validate(extension, rewrite_archive(data, changes))
                with self.assertRaises(ValidationError):
                    self.validate(extension, data[:30])

    def test_legacy_ole_compound_directory_and_vba_markers(self):
        fib = pack("<2H", 0xA5EC, 0x00C1)
        word = legacy_office("WordDocument", fib, table=True)
        bof = pack("<4H", 0x0809, 4, 0x0600, 5)
        eof = pack("<2H", 0x000A, 0)
        excel = legacy_office("Workbook", bof + eof)
        self.assertEqual(self.validate("doc", word).mime, MIME["doc"])
        self.assertEqual(self.validate("xls", excel).mime, MIME["xls"])
        for extension, data in (
            ("doc", excel), ("xls", word), ("doc", word[:512]),
            ("doc", legacy_office("WordDocument", fib)),
            ("doc", legacy_office("WordDocument", fib, table=True, extra_dir="_VBA_PROJECT_CUR")),
            ("xls", legacy_office("Workbook", bof + pack("<HHIBB", 0x0085, 6, 0, 0, 1) + eof)),
        ):
            with self.assertRaises(ValidationError):
                self.validate(extension, data)

    def test_ooxml_rejects_wrong_main_content_type_and_macro_declarations_without_vba_parts(self):
        from xml.etree import ElementTree

        namespace = "{http://schemas.openxmlformats.org/package/2006/content-types}"
        for extension, data in office_files():
            with ZipFile(BytesIO(data)) as source:
                content_types = source.read("[Content_Types].xml")
                self.assertFalse(any("vbaproject" in name.lower() for name in source.namelist()))
            for declared_type in (
                "application/xml",
                "application/vnd.ms-word.document.macroEnabled.main+xml",
                "application/vnd.ms-excel.sheet.macroEnabled.main+xml",
            ):
                with self.subTest(extension=extension, declared_type=declared_type):
                    types = ElementTree.fromstring(content_types)
                    name = "/word/document.xml" if extension == "docx" else "/xl/workbook.xml"
                    main = next(element for element in types.findall(f"{namespace}Override")
                                if element.get("PartName") == name)
                    main.set("ContentType", declared_type)
                    with self.assertRaises(ValidationError):
                        self.validate(extension, rewrite_archive(data, {"[Content_Types].xml": ElementTree.tostring(types)}))

            with self.subTest(extension=extension, declaration="default"):
                types = ElementTree.fromstring(content_types)
                ElementTree.SubElement(types, f"{namespace}Default",
                                       Extension="bin", ContentType="application/vnd.ms-office.vbaProject")
                with self.assertRaises(ValidationError):
                    self.validate(extension, rewrite_archive(data, {"[Content_Types].xml": ElementTree.tostring(types)}))

    def test_legacy_excel_mini_stream_and_invalid_allocations(self):
        header = bytearray(legacy_office("Workbook", b"")[:512])
        pack_into("<9I", header, 40, 0, 1, 1, 0, 4096, 2, 1, END, 0)
        fat = pack("<128I", FAT, END, END, END, *([FREE] * 124))
        directory = bytearray(legacy_office("Workbook", b"")[1024:1536])
        pack_into("<IQ", directory, 116, 3, 512)
        pack_into("<IQ", directory, 128 + 116, 0, 128)
        contents = (pack("<4H", 0x0809, 4, 0x0600, 5) + pack("<2H", 0x000A, 0)).ljust(512, b"\0")
        for link, valid in ((1, True), (0, False), (200, False)):
            with self.subTest(link=link):
                mini_fat = pack("<128I", link, END, *([FREE] * 126))
                payload = bytes(header) + fat + bytes(directory) + mini_fat + contents
                if valid:
                    self.assertEqual(self.validate("xls", payload).mime, MIME["xls"])
                else:
                    with self.assertRaises(ValidationError):
                        self.validate("xls", payload)
