from django.utils.translation import gettext_lazy as _

from apps.core.enums import Half

SHEET_NAME = "Обмен"
COLUMNS = {
    "plan": _("План"),
    "code": _("Код"),
    "period": _("Ключ периода"),
    "direction": _("Номер направления"),
    "target_type": _("Тип цели"),
    "target": _("Целевое значение"),
    "actual": _("Фактическое значение"),
    "unit": _("Единица измерения"),
    "deadline": _("Срок мероприятия"),
    "report_deadline": _("Срок сдачи отчёта"),
    "comment": _("Комментарий исполнителя"),
    "status_comment": _("Комментарий ДСК"),
    "status": _("Статус"),
}


def period_key(period):
    return period_code(period.year, period.half)


def period_code(year, half):
    return f"{year:04}-{'I' if half == Half.FIRST else 'II'}"


def period_title(period):
    return _("%(half)s полугодие %(year)s") % {
        "half": "I" if period.half == Half.FIRST else "II", "year": period.year,
    }
