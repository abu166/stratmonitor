from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from django.conf import settings
from django.utils.translation import gettext_lazy as _

from apps.core.enums import ExecutionStatus
from apps.reports.deadlines import DeadlineResolver
from apps.reports.obligations import OUTSTANDING_STATES

UNASSESSED = "unassessed"
STATUS_LABELS = dict(ExecutionStatus.choices) | {UNASSESSED: _("Не оценено")}


def percentage(value, total):
    return None if not total else round(Decimal(value) * 100 / total, 1)


class ExecutionIndex:
    def __init__(self, reports, *, weight=None):
        self.counts = dict.fromkeys(STATUS_LABELS, 0)
        for report in reports:
            status = report.execution_status if report else None
            self.counts[status if status in ExecutionStatus.values else UNASSESSED] += 1
        self._calculate(weight)

    @classmethod
    def from_counts(cls, counts, *, weight):
        result = cls.__new__(cls)
        result.counts = counts
        result._calculate(weight)
        return result

    def _calculate(self, weight):
        self.assessed = sum(self.counts[status] for status in ExecutionStatus.values)
        if weight is None:
            weight = Decimal(str(settings.STRATMONITOR["partial_weight"]))
        self.ratio = Fraction(self.done + weight * self.partial) / self.assessed if self.assessed else None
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
        return DeadlineResolver.submission_delay(report)

    def __init__(self, reports, today, *, overdue=None):
        delays = []
        on_time = submitted = 0
        self.overdue = overdue if overdue is not None else 0
        for report in reports:
            if report.submitted_at:
                submitted += 1
                delay = self.delay(report)
                if delay is not None and delay > 0:
                    delays.append(delay)
                late = report.submitted_late if delay is None else delay > 0
                on_time += late is False
            if (overdue is None and report.state in OUTSTANDING_STATES and not report.reporting_period.closed_at
                    and DeadlineResolver.effective_deadline(report.reporting_period, report) < today):
                self.overdue += 1
        self._calculate(on_time, submitted, sum(delays), len(delays))

    @classmethod
    def from_totals(cls, on_time, submitted, total_delay, late, overdue):
        result = cls.__new__(cls)
        result.overdue = overdue
        result._calculate(on_time, submitted, total_delay, late)
        return result

    def _calculate(self, on_time, submitted, total_delay, late):
        self.on_time_ratio = Fraction(on_time, submitted) if submitted else None
        self.on_time = percentage(on_time, submitted)
        self.average_delay = round(total_delay / late, 1) if late else None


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
