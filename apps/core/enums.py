from django.db import models
from django.utils.translation import gettext_lazy as _


class Role(models.TextChoices):
    ADMIN = "admin", _("ИТ-администратор")
    DSK = "dsk", _("ДСК")
    LEADERSHIP = "leadership", _("Руководство")
    DEPT_HEAD = "dept_head", _("Руководитель департамента")
    STAFF = "staff", _("Сотрудник департамента")
    OFFICIAL = "official", _("Должностное лицо (ректор, проректор)")


class TargetType(models.TextChoices):
    AMOUNT = "amount", _("Сумма")
    PERCENT = "percent", _("Процент или количество")
    BINARY = "binary", _("Выполнено / не выполнено")


class ExecutionStatus(models.TextChoices):
    DONE = "done", _("ИСПОЛНЕНО")
    PARTIAL = "partial", _("ЧАСТИЧНО ИСПОЛНЕНО")
    IN_PROGRESS = "in_progress", _("В РАБОТЕ")
    NOT_DONE = "not_done", _("НЕ ИСПОЛНЕНО")

    @property
    def color(self):
        return {
            self.DONE: "bg-emerald-100 text-emerald-800",
            self.PARTIAL: "bg-amber-100 text-amber-900",
            self.IN_PROGRESS: "bg-sky-100 text-sky-800",
            self.NOT_DONE: "bg-rose-100 text-rose-800",
        }[self]


class ReportState(models.TextChoices):
    DRAFT = "draft", _("Черновик")
    SUBMITTED = "submitted", _("Отправлен (на проверке)")
    RETURNED = "returned", _("Возвращён на доработку")
    ACCEPTED = "accepted", _("Принят")

    @property
    def color(self):
        return {
            self.DRAFT: "bg-slate-100 text-slate-800",
            self.SUBMITTED: "bg-sky-100 text-sky-800",
            self.RETURNED: "bg-amber-100 text-amber-900",
            self.ACCEPTED: "bg-emerald-100 text-emerald-800",
        }[self]


class Half(models.IntegerChoices):
    FIRST = 1, _("Первый период")
    SECOND = 2, _("Второй период")


PERIOD_MONTHS = {Half.FIRST: _("Январь — сентябрь"), Half.SECOND: _("Октябрь — декабрь")}
UNASSESSED_LABEL = _("Не оценено")


class JobStatus(models.TextChoices):
    QUEUED = "queued", _("В очереди")
    RUNNING = "running", _("Выполняется")
    DONE = "done", _("Готово")
    FAILED = "failed", _("Ошибка")


class ExportFormat(models.TextChoices):
    XLSX = "xlsx", "Excel"
    DOCX = "docx", "Word"
    ZIP = "zip", "ZIP"


class ImportSource(models.TextChoices):
    XLSX = "xlsx", "Excel"
    DOCX = "docx", "Word"


class ImportStatus(models.TextChoices):
    UPLOADED = "uploaded", _("Загружен")
    MAPPED = "mapped", _("Столбцы сопоставлены")
    PREVIEWED = "previewed", _("Просмотрен")
    COMMITTED = "committed", _("Применён")
    FAILED = "failed", _("Ошибка")


class ImportAction(models.TextChoices):
    CREATE = "create", _("Создать")
    UPDATE = "update", _("Обновить")
    SKIP = "skip", _("Пропустить")


class AuditAction(models.TextChoices):
    LOGIN = "login", _("Вход")
    CREATE = "create", _("Создание")
    UPDATE = "update", _("Изменение")
    DELETE = "delete", _("Удаление")
    ROLE_CHANGED = "role_changed", _("Изменение роли")
    ASSIGNEES_CHANGED = "assignees_changed", _("Изменение исполнителей")
    OBSERVERS_CHANGED = "observers_changed", _("Изменение наблюдателей")
    DEADLINE_CHANGED = "deadline_changed", _("Изменение срока")
    PERIOD_CLOSED = "period_closed", _("Закрытие периода")
    PERIOD_REOPENED = "period_reopened", _("Открытие периода")
    PASSWORD_LINK = "password_link", _("Отправка ссылки установки пароля")
    PASSWORD_SET = "password_set", _("Установка пароля")
    SESSIONS_REVOKED = "sessions_revoked", _("Завершение всех сеансов")
    REPORT_SAVED = "report_saved", _("Сохранение отчёта")
    REPORT_SUBMITTED = "report_submitted", _("Отправка отчёта")
    REPORT_RETURNED = "report_returned", _("Возврат отчёта")
    REPORT_REOPENED = "report_reopened", _("Повторное открытие отчёта")
    STATUS_ASSIGNED = "status_assigned", _("Присвоение статуса")
    FILE_UPLOADED = "file_uploaded", _("Загрузка документа")
    FILE_DELETED = "file_deleted", _("Удаление документа")
    EXPORT = "export", _("Выгрузка")
    IMPORT = "import", _("Импорт")
