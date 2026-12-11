from django import forms
from django.utils.translation import gettext_lazy as _

from apps.analytics.forms import ReportingFilters
from apps.core.enums import ExportFormat
from apps.core.forms import DateInput, SubmissionForm


class ExportRequestForm(ReportingFilters, SubmissionForm):
    format = forms.ChoiceField(choices=ExportFormat.choices, label=_("Формат"))
    start = forms.DateField(label=_("Начало диапазона"), widget=DateInput)
    end = forms.DateField(label=_("Конец диапазона"), widget=DateInput)
    field_order = ["format", "start", "end", "plan_year", "year", "direction", "department", "status"]

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["end"] < data["start"]:
            self.add_error("end", _("Конец диапазона должен быть не раньше начала."))
        return data

    def export_filters(self):
        data = self.cleaned_data
        return {
            "start": data["start"].isoformat(), "end": data["end"].isoformat(),
            "plan_year": data["plan_year"],
            "year": data["year"],
            "direction": data["direction"].pk if data["direction"] else None,
            "department": data["department"].pk if data["department"] else None,
            "status": data["status"],
        }


class RegenerateExportForm(SubmissionForm):
    """The owned source export supplies all parameters."""
