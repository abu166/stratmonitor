from copy import deepcopy
from decimal import Decimal
from io import BytesIO
from itertools import groupby
from zipfile import ZIP_DEFLATED, ZipFile

from django.utils.formats import localize
from django.utils.translation import gettext as _
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.shared import Mm, Pt
from lxml import etree

from apps.core.private_files import open_private
from apps.analytics.metrics import STATUS_LABELS
from apps.reports.deadlines import DeadlineResolver

from .data import date_label, event_status
from .excel import INVALID_XML


def submitted_on_time(report):
    late = DeadlineResolver.was_submitted_late(report)
    delay = DeadlineResolver.submission_delay(report)
    if delay is not None and delay > 0:
        return _("Нет · %(days)s дн.") % {"days": delay}
    return {True: _("Нет"), False: _("Да"), None: None}[late]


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


class WordReportBuilder:
    @staticmethod
    def _table(document, headers):
        table = document.add_table(rows=1, cols=len(headers))
        table.style = "Light Shading Accent 1"
        table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for cell, label in zip(table.rows[0].cells, headers, strict=True):
            cell.text = text(label)
            cell.paragraphs[0].runs[0].bold = True
        return table

    @staticmethod
    def _fill(cells, values):
        for cell, value in zip(cells, values, strict=True):
            cell.text = text(value)

    def _small_table(self, document, headers, rows):
        table = self._table(document, headers)
        for values in rows:
            self._fill(table.add_row().cells, values)

    @staticmethod
    def _write_element(xml, element):
        xml.write(element)
        element.getparent().remove(element)

    def _write_direction(self, xml, document, data, direction):
        heading = document.add_heading(text(direction), level=2)
        self._write_element(xml, heading._p)
        table = self._table(document, [
            _("Мероприятие"), _("Период"), _("Статус"), _("Комментарий исполнителя"), _("Комментарий ДСК"), _("В срок"),
        ])
        element = table._tbl
        with xml.element(element.tag):
            for child in element:
                xml.write(child)
            row = table.add_row()
            runs = [cell.paragraphs[0].add_run()._r for cell in row.cells]
            for report in data.report_rows(direction_id=direction.pk).iterator(chunk_size=500):
                values = (
                    str(report.event), str(report.reporting_period), event_status(report),
                    report.executor_comment, report.status_comment, submitted_on_time(report),
                )
                for run, value in zip(runs, values, strict=True):
                    set_run_text(run, value)
                xml.write(row._tr)
        element.getparent().remove(element)

        heading = document.add_heading(level=3)
        bullet = document.add_paragraph(style="List Bullet")
        heading_text, bullet_text = heading.add_run()._r, bullet.add_run()._r
        for _report_id, files in groupby(data.evidence(direction_id=direction.pk), key=lambda file: file.event_report_id):
            for index, file in enumerate(files):
                if index == 0:
                    report = file.event_report
                    set_run_text(heading_text, _("%(code)s · %(period)s · Доказательства") % {
                        "code": report.event.code, "period": report.reporting_period,
                    })
                    xml.write(heading._p)
                set_run_text(bullet_text, _("%(name)s (версия %(version)s)") % {
                    "name": file.original_name, "version": file.version,
                })
                xml.write(bullet._p)
        for paragraph in (heading, bullet):
            paragraph._p.getparent().remove(paragraph._p)

    def build(self, data, destination):
        total, directions, _departments = data.summaries()
        document = Document()
        page = document.sections[0]
        page.page_width, page.page_height = Mm(210), Mm(297)
        page.left_margin = page.right_margin = Mm(18)
        normal = document.styles["Normal"]
        normal.font.name, normal.font.size = "Calibri", Pt(11)

        heading = document.add_heading(_("Отчёт об исполнении стратегического плана"), 0)
        heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
        heading.paragraph_format.space_before = Pt(140)
        titles = data.plan_titles()
        for title in titles or [_("Стратегический план развития университета")]:
            document.add_paragraph(text(title)).alignment = WD_ALIGN_PARAGRAPH.CENTER
        document.add_paragraph(data.date_range).alignment = WD_ALIGN_PARAGRAPH.CENTER
        document.add_paragraph(_("Сформировано %(date)s") % {
            "date": date_label(data.today),
        }).alignment = WD_ALIGN_PARAGRAPH.CENTER
        document.add_page_break()
        document.add_heading(_("Сводка"), level=1)
        self._small_table(document, [_("Показатель"), _("Значение")], (
            (label, f"{text(value)}%" if is_percent and value is not None else value)
            for label, value, is_percent in total.kpis()
        ))
        document.add_heading(_("Исполнение по направлениям"), level=2)
        self._small_table(document, [_("Направление"), _("Мероприятий"), *STATUS_LABELS.values(), _("Индекс, %")], (
            (str(direction), summary.assigned, *summary.execution.counts.values(), summary.execution.index)
            for direction, summary in directions
        ))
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
                    for direction, _summary in directions:
                        self._write_direction(xml, document, data, direction)
                    xml.write(section)
