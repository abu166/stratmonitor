from django import forms
from django.conf import settings
from django.utils.translation import gettext_lazy as _

from apps.core.forms import HiddenValue
from apps.core.uploads import upload_limits_hint
from apps.plan.models import StrategicPlan
from apps.reports.files import AttachmentStorage
from apps.reports.form_fields import PeriodChoiceField
from apps.reports.models import ReportingPeriod

from .mapping import FIELDS
from .readers import HEADER_SCAN_ROWS


class ImportUploadForm(forms.Form):
    file = forms.FileField(label=_("Файл Excel или Word"), widget=forms.ClearableFileInput(
        attrs={"accept": ".xlsx,.docx"},
    ))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["file"].help_text = _("Один файл размером до %(limit)s МБ. %(request_limits)s") % {
            "limit": settings.STRATMONITOR["import_max_mb"], "request_limits": upload_limits_hint(),
        }

    def clean_file(self):
        return AttachmentStorage.validate(self.cleaned_data["file"], allowed_extensions=("xlsx", "docx"),
                                          max_mb=settings.STRATMONITOR["import_max_mb"])


class SelectTableForm(forms.Form):
    table = forms.TypedChoiceField(coerce=int, label=_("Лист Excel или таблица Word"))

    def __init__(self, *args, choices, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["table"].choices = choices
        self.fields["header_row"] = forms.IntegerField(
            min_value=1, max_value=HEADER_SCAN_ROWS, required=False, label=_("Строка заголовков"),
            help_text=_("Укажите номер первой строки заголовков или оставьте поле пустым для автоопределения."),
        )


class MappingRevisionForm(forms.Form):
    mapping_key = forms.UUIDField(required=False, widget=HiddenValue)


class ExchangePlanForm(MappingRevisionForm):
    plan = forms.ModelChoiceField(queryset=StrategicPlan.objects.all(), label=_("Стратегический план"))


class ImportMappingForm(MappingRevisionForm):
    plan = forms.ModelChoiceField(queryset=StrategicPlan.objects.all(), label=_("Стратегический план"))
    period = PeriodChoiceField(
        queryset=ReportingPeriod.objects.all(), label=_("Отчётный период"),
        help_text=_("Для импорта откройте отчётный период."),
    )

    def __init__(self, *args, headers, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [(index, _("%(column)s · %(name)s") % {
            "column": index + 1, "name": header or _("Без заголовка"),
        }) for index, header in enumerate(headers)]
        for key, (label, _aliases) in FIELDS.items():
            self.fields[key] = forms.TypedChoiceField(
                choices=[("", "—"), *choices], coerce=int, empty_value=None, required=key == "code", label=label,
            )

    def clean(self):
        data = super().clean()
        chosen = set()
        for key in FIELDS:
            index = data.get(key)
            if index is not None:
                if index in chosen:
                    self.add_error(key, _("Этот столбец уже выбран."))
                chosen.add(index)
        return data

    @property
    def mapping(self):
        return {key: self.cleaned_data[key] for key in FIELDS if self.cleaned_data.get(key) is not None}


class ImportCommitForm(forms.Form):
    apply_statuses = forms.BooleanField(required=False, label=_("Применить статусы из файла"))
    preview_key = forms.UUIDField(widget=forms.HiddenInput)


class BuildPreviewForm(forms.Form):
    mapping_key = forms.UUIDField(widget=HiddenValue)
    preview_key = forms.UUIDField(widget=HiddenValue, required=False)
