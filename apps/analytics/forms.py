from django import forms
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Department
from apps.plan.models import Direction, EventAssignee
from apps.plan.visibility import assignment_types
from apps.reports.form_fields import PeriodChoiceField
from apps.reports.models import ReportingPeriod

from .metrics import STATUS_LABELS


class ReportingFilters(forms.Form):
    plan_year = forms.IntegerField(required=False, min_value=1, max_value=9999, label=_("Год плана"))
    year = forms.IntegerField(required=False, min_value=1, max_value=9999, label=_("Целевой год"))
    direction = forms.ModelChoiceField(queryset=Direction.objects.none(), required=False, label=_("Направление"))
    department = forms.ModelChoiceField(queryset=Department.objects.none(), required=False, label=_("Департамент"))
    status = forms.ChoiceField(
        choices=[("", _("Все статусы")), *STATUS_LABELS.items()], required=False, label=_("Статус исполнения"),
    )

    def __init__(self, *args, events, **kwargs):
        super().__init__(*args, **kwargs)
        department_type, _ = assignment_types()
        assignments = EventAssignee.objects.filter(event__in=events, assignable_type=department_type)
        self.fields["direction"].queryset = Direction.objects.filter(pk__in=events.values("direction_id"))
        self.fields["department"].queryset = Department.objects.filter(pk__in=assignments.values("assignable_id"))


class DashboardFilterForm(ReportingFilters):
    period = PeriodChoiceField(queryset=ReportingPeriod.objects.all(), required=False,
                                    label=_("Отчётный период"), empty_label=_("Текущий период"))
    field_order = ("plan_year", "year", "period", "direction", "department", "status")
