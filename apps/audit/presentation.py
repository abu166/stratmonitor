from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.utils.translation import gettext_lazy as _

from apps.core.enums import PERIOD_MONTHS, UNASSESSED_LABEL, ExecutionStatus, ExportFormat, ReportState, Role, TargetType


FIELD_LABELS = {
    "actual_binary": _("Фактическое выполнение"),
    "actual_value": _("Фактическое значение"),
    "after": _("Стало"),
    "apply_statuses": _("Применить статусы из файла"),
    "approval_ref": _("Номер приказа"),
    "approved_at": _("Дата утверждения"),
    "assignable_id": _("Номер исполнителя"),
    "assignable_type_id": _("Тип исполнителя"),
    "assignments": _("Исполнители"),
    "before": _("Было"),
    "closed_at": _("Дата закрытия"),
    "code": _("Код"),
    "color": _("Цвет"),
    "comment": _("Комментарий"),
    "date_from": _("Дата с"),
    "date_to": _("Дата по"),
    "deadline": _("Срок мероприятия"),
    "deadline_override": _("Индивидуальный срок отчёта"),
    "deleted_at": _("Дата удаления"),
    "department": _("Департамент"),
    "description": _("Описание"),
    "direction": _("Направление"),
    "email": _("Электронная почта"),
    "event_id": _("Номер мероприятия"),
    "execution_status": _("Статус исполнения"),
    "executor_comment": _("Комментарий исполнителя"),
    "first_name": _("Имя"),
    "format": _("Формат выгрузки"),
    "from_status": _("Предыдущий статус"),
    "half": _("Период"),
    "head_user": _("Руководитель"),
    "is_active": _("Активность"),
    "is_lead": _("Главный исполнитель"),
    "landline": _("Городской телефон"),
    "last_name": _("Фамилия"),
    "mail_optional_default": _("Необязательные письма по умолчанию"),
    "max_upload_mb": _("Максимальный размер документа, МБ"),
    "name": _("Название"),
    "note": _("Примечание"),
    "number": _("Номер"),
    "observers": _("Наблюдатели"),
    "organization_name": _("Название организации"),
    "origin": _("Источник"),
    "partial_weight": _("Вес частичного исполнения"),
    "patronymic": _("Отчество"),
    "period": _("Отчётный период"),
    "phone": _("Телефон"),
    "phone_internal": _("Внутренний номер"),
    "phone_mobile": _("Мобильный телефон"),
    "phone_mobile_changed": _("Мобильный телефон изменён"),
    "plan": _("Стратегический план"),
    "plan_year": _("Год плана"),
    "position": _("Должность"),
    "previous_export_id": _("Номер предыдущей выгрузки"),
    "reason": _("Причина изменения"),
    "responsible_user_id": _("Ответственный сотрудник"),
    "return_comment": _("Комментарий для доработки"),
    "returned_at": _("Дата возврата"),
    "role": _("Роль"),
    "room": _("Кабинет"),
    "rows": _("Количество строк"),
    "short_name": _("Краткое название"),
    "sort": _("Порядок сортировки"),
    "state": _("Состояние отчёта"),
    "status": _("Статус исполнения"),
    "status_comment": _("Комментарий к статусу"),
    "status_set_at": _("Дата присвоения статуса"),
    "status_set_by": _("Кто присвоил статус"),
    "strategic_plan": _("Стратегический план"),
    "submission_deadline": _("Крайний срок приёма"),
    "submission_opens_on": _("Начало приёма отчётов"),
    "submitted_at": _("Дата отправки"),
    "submitted_by": _("Кто отправил отчёт"),
    "submitted_deadline": _("Срок на момент отправки"),
    "submitted_late": _("Отправлен с опозданием"),
    "target_type": _("Тип цели"),
    "target_value": _("Целевое значение"),
    "target_year": _("Целевой год"),
    "title": _("Название"),
    "to_status": _("Новый статус"),
    "unit": _("Единица измерения"),
    "version": _("Версия файла"),
    "year": _("Год"),
    "year_from": _("Начальный год"),
    "year_to": _("Конечный год"),
}
STATUS_LABELS = dict(ExecutionStatus.choices) | {"unassessed": UNASSESSED_LABEL}
ENUM_LABELS = dict.fromkeys(("status", "from_status", "to_status", "execution_status"), STATUS_LABELS) | {
    "role": dict(Role.choices), "state": dict(ReportState.choices), "target_type": dict(TargetType.choices),
    "half": PERIOD_MONTHS, "format": dict(ExportFormat.choices),
    "origin": {"self_service": _("Самостоятельный запрос пользователя")},
}
DATE_FIELDS = {
    "approved_at", "closed_at", "date_from", "date_to", "deadline", "deadline_override", "deleted_at",
    "returned_at", "status_set_at", "submission_deadline", "submission_opens_on", "submitted_at", "submitted_deadline",
}


def without_mobile(value):
    if isinstance(value, dict):
        redacted = {key: without_mobile(item) for key, item in value.items() if key != "phone_mobile"}
        if "phone_mobile" in value:
            redacted["phone_mobile_changed"] = True
        return redacted
    if isinstance(value, list):
        return [without_mobile(item) for item in value]
    return value


def audit_entry(entry, *, include_request=False, include_mobile=False):
    changes = entry.changes if include_mobile else without_mobile(entry.changes)
    result = {
        "pk": entry.pk, "created_at": entry.created_at, "user": entry.user, "subject_id": entry.subject_id,
        "get_action_display": entry.get_action_display(), "get_subject_type_display": entry.get_subject_type_display(),
        "changes": changes, "localized_changes": audit_value(changes),
    }
    if include_request:
        result.update(ip=entry.ip, user_agent=entry.user_agent)
    return result


def audit_value(value, field=None):
    if isinstance(value, dict):
        return {"fields": [
            (FIELD_LABELS.get(key, _("Поле записи")), audit_value(item, field if key in {"before", "after"} else key))
            for key, item in value.items()
        ]}
    if isinstance(value, list) and value:
        return {"children": [audit_value(item, field) for item in value]}
    return {"text": value_label(value, field)}


def value_label(value, field):
    if value is None or value == "" or value == []:
        return "—"
    if isinstance(value, bool):
        return _("Да") if value else _("Нет")
    if field in ENUM_LABELS:
        return ENUM_LABELS[field].get(value, _("Неизвестное значение"))
    if field in DATE_FIELDS and isinstance(value, str):
        try:
            if len(value) == 10 and (day := parse_date(value)):
                return day.strftime("%d.%m.%Y")
            if (timestamp := parse_datetime(value)) and timezone.is_aware(timestamp):
                return timezone.localtime(timestamp).strftime("%d.%m.%Y %H:%M")
        except ValueError:
            pass
    return value
