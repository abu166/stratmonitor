from decimal import Decimal
from itertools import groupby

from django.utils.formats import localize
from django.utils.translation import gettext as _
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.shared import Mm, Pt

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


class WordReportBuilder:
    @staticmethod
    def _table(document, headers, rows):
        table = document.add_table(rows=1, cols=len(headers))
        table.style = "Light Shading Accent 1"
        table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for cell, label in zip(table.rows[0].cells, headers, strict=True):
            cell.text = text(label)
            cell.paragraphs[0].runs[0].bold = True
        for values in rows:
            for cell, value in zip(table.add_row().cells, values, strict=True):
                cell.text = text(value)

    def build(self, data, destination):
        document = Document()
        page = document.sections[0]
        page.page_width, page.page_height = Mm(210), Mm(297)
        page.left_margin = page.right_margin = Mm(18)
        normal = document.styles["Normal"]
        normal.font.name, normal.font.size = "Calibri", Pt(11)

        heading = document.add_heading(_("Отчёт об исполнении стратегического плана"), 0)
        heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
        heading.paragraph_format.space_before = Pt(140)
        titles = dict.fromkeys(result.event.strategic_plan.title for result in data.results)
        for title in titles or [_("Стратегический план развития университета")]:
            document.add_paragraph(text(title)).alignment = WD_ALIGN_PARAGRAPH.CENTER
        document.add_paragraph(data.date_range).alignment = WD_ALIGN_PARAGRAPH.CENTER
        document.add_paragraph(_("Сформировано %(date)s") % {
            "date": date_label(data.today),
        }).alignment = WD_ALIGN_PARAGRAPH.CENTER
        document.add_page_break()
        document.add_heading(_("Сводка"), level=1)
        self._table(document, [_("Показатель"), _("Значение")], (
            (label, f"{text(value)}%" if is_percent and value is not None else value)
            for label, value, is_percent in data.summary.kpis()
        ))
        document.add_heading(_("Исполнение по направлениям"), level=2)
        self._table(document, [_("Направление"), _("Мероприятий"), *STATUS_LABELS.values(), _("Индекс, %")], (
            (str(direction), summary.assigned, *summary.execution.counts.values(), summary.execution.index)
            for direction, summary in data.directions
        ))
        groups = groupby(sorted(data.results, key=lambda item: (item.event.direction.number, item.event.direction_id)),
                         key=lambda item: item.event.direction)
        for direction, results in groups:
            items = list(results)
            document.add_heading(text(direction), level=2)
            self._table(document, [
                _("Мероприятие"), _("Период"), _("Статус"), _("Комментарий исполнителя"), _("Комментарий ДСК"), _("В срок"),
            ], (
                (str(item.event), str(item.report.reporting_period), event_status(item.report),
                 item.report.executor_comment, item.report.status_comment,
                 submitted_on_time(item.report))
                for item in items
            ))
            for item in items:
                files = item.report.attachments.all()
                if files:
                    document.add_heading(text(_("%(code)s · %(period)s · Доказательства") % {
                        "code": item.event.code, "period": item.report.reporting_period,
                    }), level=3)
                    for file in files:
                        document.add_paragraph(text(_("%(name)s (версия %(version)s)") % {
                            "name": file.original_name, "version": file.version,
                        }), style="List Bullet")
        with open_private(destination, "wb") as output:
            document.save(output)
