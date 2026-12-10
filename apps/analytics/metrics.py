from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings
from django.utils.translation import gettext_lazy as _

from apps.core.enums import ExecutionStatus
from apps.reports.deadlines import DeadlineResolver

UNASSESSED = "unassessed"
STATUS_LABELS = dict(ExecutionStatus.choices) | {UNASSESSED: _("Не оценено")}


def percentage(value, total):
    return None if not total else round(Decimal(value) * 100 / total, 1)


class ExecutionIndex:
    def __init__(self, reports):
        self.counts = dict.fromkeys(STATUS_LABELS, 0)
        for report in reports:
            status = report.execution_status if report else None
            self.counts[status if status in ExecutionStatus.values else UNASSESSED] += 1
        self.assessed = sum(self.counts[status] for status in ExecutionStatus.values)
        weight = Decimal(str(settings.STRATMONITOR["partial_weight"]))
        self.index = percentage(self.done + weight * self.partial, self.assessed)
        self.done_percent = percentage(self.done, self.assessed)

    @property
    def done(self):
        return self.counts[ExecutionStatus.DONE]

    @property
    def partial(self):
        return self.counts[ExecutionStatus.PARTIAL]


class Timeliness:
    @staticmethod
    def delay(report):
        if report.submitted_at is None:
            return None
        return (DeadlineResolver.local_date(report.submitted_at)
                - DeadlineResolver.effective_deadline(report.reporting_period, report)).days

    def __init__(self, reports, today):
        submissions = Counter()
        self.overdue = 0
        for report in reports:
            delay = self.delay(report)
            if delay is not None:
                submissions[delay] += 1
            elif DeadlineResolver.effective_deadline(report.reporting_period, report) < today:
                self.overdue += 1
        late_count = sum(count for delay, count in submissions.items() if delay > 0)
        self.on_time = percentage(submissions.total() - late_count, submissions.total())
        self.average_delay = round(sum(
            delay * count for delay, count in submissions.items() if delay > 0
        ) / late_count, 1) if late_count else None


@dataclass(frozen=True)
class Summary:
    assigned: int
    execution: ExecutionIndex
    timing: Timeliness
    reviewing: int

    def kpis(self):
        return [
            (_("Всего мероприятий"), self.assigned, False),
            (_("Исполнено, %"), self.execution.done_percent, True),
            (_("Индекс исполнения"), self.execution.index, True),
            (_("Просрочено"), self.timing.overdue, False),
            (_("На проверке"), self.reviewing, False),
        ]

    def table_values(self):
        return [self.assigned, *self.execution.counts.values(), self.execution.index, self.timing.on_time,
                self.timing.average_delay, self.timing.overdue]


DEPARTMENT_HEADERS = [
    _("Департамент"), _("Назначено"), _("Исполнено"), _("Частично исполнено"), _("В работе"),
    _("Не исполнено"), _("Не оценено"), _("Индекс, %"), _("В срок, %"),
    _("Средняя задержка, дн."), _("Просрочено"),
]
