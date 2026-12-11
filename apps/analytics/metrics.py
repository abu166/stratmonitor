from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from django.conf import settings
from django.utils.translation import gettext_lazy as _

from apps.core.enums import UNASSESSED_LABEL, ExecutionStatus
from apps.reports.deadlines import DeadlineResolver
from apps.reports.obligations import OUTSTANDING_STATES, UNASSESSED

STATUS_LABELS = dict(ExecutionStatus.choices) | {UNASSESSED: UNASSESSED_LABEL}


EXECUTION_HEADERS = (
    _("Мероприятий"), _("Сохранённых отчётов"), _("Отчёты не созданы"),
    *STATUS_LABELS.values(), _("Индекс, %"),
)
DIRECTION_HEADERS = (_("Направление"), *EXECUTION_HEADERS)
DEPARTMENT_HEADERS = (
    _("Департамент"), *EXECUTION_HEADERS, _("В срок, %"), _("Средняя задержка, дн."), _("Просрочено"),
)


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
        return DeadlineResolver.submission_timing(report).delay

    def __init__(self, reports, today, *, overdue=None):
        delays = []
        on_time = submitted = 0
        self.overdue = overdue if overdue is not None else 0
        for report in reports:
            if report.submitted_at:
                submitted += 1
                timing = DeadlineResolver.submission_timing(report)
                if timing.delay is not None and timing.delay > 0:
                    delays.append(timing.delay)
                on_time += timing.late is False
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
    saved_reports: int
    missing_reports: int

    def kpis(self):
        return [
            (_("Всего мероприятий"), self.assigned, False),
            (_("Исполнено, %"), self.execution.done_percent, True),
            (_("Индекс исполнения"), self.execution.index, True),
            (_("Просрочено"), self.timing.overdue, False),
            (_("На проверке"), self.reviewing, False),
            (_("Сохранённые отчёты"), self.saved_reports, False),
            (_("Отчёты не созданы"), self.missing_reports, False),
        ]

    def execution_values(self):
        counts = self.execution.counts
        return [
            self.assigned, self.saved_reports, self.missing_reports,
            *(counts[status] for status in STATUS_LABELS), self.execution.index,
        ]

    def table_values(self):
        return [*self.execution_values(), self.timing.on_time, self.timing.average_delay, self.timing.overdue]
