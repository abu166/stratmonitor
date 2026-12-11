from copy import deepcopy
from decimal import Decimal
from io import BytesIO
from itertools import groupby
from zipfile import ZIP_DEFLATED, ZipFile

from django.utils.formats import localize
from django.utils.translation import gettext as _
from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION_START
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from lxml import etree

from apps.analytics.metrics import DIRECTION_HEADERS
from apps.core.office_text import INVALID_XML
from apps.core.private_files import open_private
from apps.core.typography import russian_count
from apps.reports.deadlines import DeadlineResolver
from apps.reports.exchange import period_title

from .data import actual_and_target, date_label, event_status


def submitted_on_time(report):
    timing = DeadlineResolver.submission_timing(report)
    if timing.delay is not None and timing.delay > 0:
        return _("Нет · %(days)s") % {"days": russian_count(timing.delay, _("день"), _("дня"), _("дней"))}
    return {True: _("Нет"), False: _("Да"), None: None}[timing.late]


def text(value):
    if value is None:
        return "—"
    if isinstance(value, (float, Decimal)):
        return localize(value)
    return INVALID_XML.sub("", str(value))


def set_run_text(run, value):
    value = text(value)
    if any(character in value for character in "\t\n\r"):
        run.text = value
    else:
        run.clear_content()
        if value:
            run.add_t(value)


TABLE_PARAGRAPH_STYLE = "Report Table Text"


def page_field(paragraph, name):
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), name)
    field.set(qn("w:dirty"), "true")
    run = OxmlElement("w:r")
    value = OxmlElement("w:t")
    value.text = "1"
    run.append(value)
    field.append(run)
    paragraph._p.append(field)


def style_document(document):
    headings = ("Title", "Heading 1", "Heading 2", "Heading 3")
    for name in ("Normal", *headings, "List Bullet", "Footer"):
        style = document.styles[name]
        style.font.name, style.font.size = "Times New Roman", Pt(14)
        style.font.color.rgb = RGBColor(0, 0, 0)
        if name in headings:
            style.font.bold = True
            style.font.italic = False
        fonts = style.element.rPr.rFonts
        for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn(f"w:{attribute}"), None)
        for attribute in ("eastAsia", "cs"):
            fonts.set(qn(f"w:{attribute}"), "Times New Roman")
    title_properties = document.styles["Title"].element.pPr
    title_border = title_properties.find(qn("w:pBdr"))
    if title_border is not None:
        title_properties.remove(title_border)
    table_text = document.styles.add_style(TABLE_PARAGRAPH_STYLE, WD_STYLE_TYPE.PARAGRAPH)
    table_text.base_style = document.styles["Normal"]
    table_text.font.name, table_text.font.size = "Times New Roman", Pt(12)
    table_text.paragraph_format.line_spacing = 1.0
    table_text.paragraph_format.space_after = Pt(0)


class WordReportBuilder:
    @staticmethod
    def _table(document, headers):
        table = document.add_table(rows=1, cols=len(headers))
        borders = OxmlElement("w:tblBorders")
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            border = OxmlElement(f"w:{edge}")
            border.set(qn("w:val"), "single")
            border.set(qn("w:sz"), "4")
            border.set(qn("w:color"), "000000")
            borders.append(border)
        table._tbl.tblPr.insert_element_before(borders, "w:tblLook")

        header = table.rows[0]
        header._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for cell, label in zip(header.cells, headers, strict=True):
            shading = OxmlElement("w:shd")
            shading.set(qn("w:val"), "clear")
            shading.set(qn("w:fill"), "E7E7E7")
            cell._tc.get_or_add_tcPr().append(shading)
            paragraph = cell.paragraphs[0]
            paragraph.style = TABLE_PARAGRAPH_STYLE
            paragraph.add_run(text(label)).bold = True
        return table

    @staticmethod
    def _fill(cells, values):
        for cell, value in zip(cells, values, strict=True):
            paragraph = cell.paragraphs[0]
            paragraph.style = TABLE_PARAGRAPH_STYLE
            paragraph.add_run(text(value))

    def _small_table(self, document, headers, rows, *, widths=None):
        table = self._table(document, headers)
        if widths is not None:
            table.autofit = False
            for column, cell, width in zip(table.columns, table.rows[0].cells, widths, strict=True):
                column.width = cell.width = Mm(width)
        for values in rows:
            self._fill(table.add_row().cells, values)

    @staticmethod
    def _write_element(xml, element):
        xml.write(element)
        element.getparent().remove(element)

    def _write_direction(self, xml, document, data, direction, number):
        heading = document.add_heading(f"2.{number} {text(direction)}", level=2)
        self._write_element(xml, heading._p)
        table = self._table(document, [
            _("Мероприятие"), _("Период"), _("Цель / факт"), _("Статус"), _("Комментарий исполнителя"),
            _("Комментарий ДСК"), _("В срок"),
        ])
        element = table._tbl
        with xml.element(element.tag):
            for child in element:
                xml.write(child)
            row = table.add_row()
            row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            self._fill(row.cells, [""] * len(table.columns))
            runs = [cell.paragraphs[0].runs[0]._r for cell in row.cells]
            for report in data.report_rows(direction_id=direction.pk).iterator(chunk_size=500):
                actual, target = actual_and_target(report.event, report)
                goal = f"{text(target)} / {text(actual)}"
                if report.event.unit:
                    goal += f"\u00a0{report.event.unit}"
                values = (
                    str(report.event), period_title(report.reporting_period), goal, event_status(report),
                    report.executor_comment, report.status_comment, submitted_on_time(report),
                )
                for run, value in zip(runs, values, strict=True):
                    set_run_text(run, value)
                xml.write(row._tr)
        element.getparent().remove(element)

        heading = document.add_heading(level=3)
        bullet = document.add_paragraph(style="List Bullet")
        heading_text, bullet_text = heading.add_run()._r, bullet.add_run()._r
        grouped = groupby(data.evidence(direction_id=direction.pk), key=lambda file: file.event_report_id)
        for evidence_number, (_report_id, files) in enumerate(grouped, 1):
            for index, file in enumerate(files):
                if index == 0:
                    report = file.event_report
                    set_run_text(heading_text, _("%(section)s Доказательства · %(code)s · %(period)s") % {
                        "section": f"2.{number}.{evidence_number}",
                        "code": report.event.code, "period": period_title(report.reporting_period),
                    })
                    xml.write(heading._p)
                set_run_text(bullet_text, _("%(name)s (версия %(version)s, ID %(id)s)") % {
                    "name": file.original_name, "version": file.version, "id": file.pk,
                })
                xml.write(bullet._p)
        for paragraph in (heading, bullet):
            paragraph._p.getparent().remove(paragraph._p)

    @staticmethod
    def _setup_title_page(document, data):
        page = document.sections[0]
        page.page_width, page.page_height = Mm(210), Mm(297)
        page.left_margin = page.right_margin = Mm(18)
        style_document(document)
        footer = page.footer.paragraphs[0]
        footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
        footer.add_run(_("стр. "))
        page_field(footer, "PAGE")
        footer.add_run(_(" из "))
        page_field(footer, "NUMPAGES")

        heading = document.add_heading(_("Отчёт об исполнении стратегического плана"), 0)
        heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
        heading.paragraph_format.space_before = Pt(140)
        titles = data.plan_titles()
        for title in titles or [_("Стратегический план развития университета")]:
            document.add_paragraph(text(title)).alignment = WD_ALIGN_PARAGRAPH.CENTER
        document.add_paragraph(text(data.department_name or _("Все подразделения"))).alignment = WD_ALIGN_PARAGRAPH.CENTER
        for period in data.periods:
            document.add_paragraph(period.option_label).alignment = WD_ALIGN_PARAGRAPH.CENTER
        document.add_paragraph(data.date_range).alignment = WD_ALIGN_PARAGRAPH.CENTER
        title_end = document.add_paragraph(_("Сформировано %(date)s") % {
            "date": date_label(data.today),
        })
        title_end.alignment = WD_ALIGN_PARAGRAPH.CENTER
        landscape = document.add_section(WD_SECTION_START.NEW_PAGE)
        landscape.orientation = WD_ORIENT.LANDSCAPE
        landscape.page_width, landscape.page_height = Mm(297), Mm(210)
        # Anchor the section break to the last title line instead of an empty paragraph.
        section_break = document.paragraphs[-1]._p
        title_end._p.set_sectPr(section_break.pPr.sectPr)
        section_break.getparent().remove(section_break)

    def _write_package(self, document, data, destination, directions):
        package = BytesIO()
        document.save(package)
        with (ZipFile(package) as template, open_private(destination, "wb") as output,
              ZipFile(output, "w", compression=ZIP_DEFLATED) as archive):
            for name in template.namelist():
                if name != "word/document.xml":
                    archive.writestr(name, template.read(name))
            root = document._element
            body = root.body
            section = deepcopy(body.sectPr)
            with archive.open("word/document.xml", "w", force_zip64=True) as part, etree.xmlfile(part) as xml:
                xml.write_declaration()
                with xml.element(root.tag, attrib=root.attrib, nsmap=root.nsmap), xml.element(body.tag):
                    for element in list(body):
                        if element is not body.sectPr:
                            self._write_element(xml, element)
                    if directions:
                        self._write_element(xml, document.add_heading(_("2. Мероприятия"), level=1)._p)
                    for number, (direction, _summary) in enumerate(directions, 1):
                        self._write_direction(xml, document, data, direction, number)
                    signature = document.add_paragraph(_("Руководитель ДСК ____________________ ФИО"))
                    signature.paragraph_format.keep_with_next = True
                    self._write_element(xml, signature._p)
                    self._write_element(xml, document.add_paragraph(_("Дата ____________________"))._p)
                    xml.write(section)

    def build(self, data, destination):
        total, directions, _departments = data.summaries()
        document = Document()
        self._setup_title_page(document, data)
        document.add_heading(_("1. Сводка"), level=1)
        self._small_table(document, [_("Показатель"), _("Значение")], (
            (label, f"{text(value)}\u00a0%" if is_percent and value is not None else value)
            for label, value, is_percent in total.kpis()
        ))
        document.add_heading(_("1.1 Исполнение по направлениям"), level=2)
        self._small_table(
            document, DIRECTION_HEADERS,
            data.direction_rows(directions),
            widths=(39, 28, 29, 29, 23, 27, 19, 27, 24, 19),
        )
        self._write_package(document, data, destination, directions)
