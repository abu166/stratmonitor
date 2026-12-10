from django import forms
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Department
from apps.core.decimals import DECIMAL_PLACES, PORTABLE_DECIMAL_DIGITS
from apps.core.enums import ExecutionStatus
from apps.core.forms import ActionForm, DateInput, LocalizedDecimalField
from apps.core.system_settings import current_settings
from apps.core.uploads import upload_limits_hint
from apps.plan.models import Direction

from .files import AttachmentStorage
from .models import ReportingPeriod


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class EvidenceField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        clean_file = super().clean
        if not data:
            return []
        limit = current_settings().max_upload_mb
        return [AttachmentStorage.validate(clean_file(item), max_mb=limit) for item in data]


class ReportDraftForm(forms.Form):
    actual_value = LocalizedDecimalField(
        label=_("Фактическое значение"), max_digits=PORTABLE_DECIMAL_DIGITS, decimal_places=DECIMAL_PLACES,
        required=False,
    )
    actual_binary = forms.TypedChoiceField(
        label=_("Фактическое выполнение"), required=False, empty_value=None,
        choices=[("", _("Не указано")), ("yes", _("Да")), ("no", _("Нет"))], coerce=lambda value: value == "yes",
    )
    executor_comment = forms.CharField(label=_("Комментарий исполнителя"), widget=forms.Textarea, required=False)
    attachments = EvidenceField(
        label=_("Подтверждающие документы"), required=False,
        widget=MultipleFileInput(attrs={"accept": ".pdf,.doc,.docx,.xls,.xlsx,.jpg,.jpeg,.png"}),
    )

    def __init__(self, *args, report, **kwargs):
        field = "actual_binary" if report.event.is_binary else "actual_value"
        actual = getattr(report, field)
        if field == "actual_binary" and actual is not None:
            actual = "yes" if actual else "no"
        super().__init__(*args, initial={field: actual, "executor_comment": report.executor_comment}, **kwargs)
        self.fields["attachments"].help_text = upload_limits_hint()
        del self.fields["actual_value" if report.event.is_binary else "actual_binary"]
        if not report.event.is_binary and report.event.unit:
            self.fields["actual_value"].help_text = _("Единица измерения: %(unit)s.") % {"unit": report.event.unit}


class ReportSubmitForm(ReportDraftForm):
    pass


class StatusForm(forms.Form):
    status = forms.ChoiceField(label=_("Статус исполнения"), choices=ExecutionStatus.choices, widget=forms.RadioSelect)
    comment = forms.CharField(label=_("Комментарий к статусу"), required=False, widget=forms.Textarea(attrs={"rows": 2}))
    reason = forms.CharField(label=_("Причина изменения статуса"), required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, report, **kwargs):
        kwargs.setdefault("prefix", "status")
        super().__init__(*args, initial={"status": report.execution_status, "comment": report.status_comment}, **kwargs)

    def clean(self):
        values = super().clean()
        status = values.get("status")
        if status in {ExecutionStatus.PARTIAL, ExecutionStatus.NOT_DONE} and not values.get("comment"):
            self.add_error("comment", _("Для выбранного статуса укажите комментарий."))
        if status and self.initial["status"] and status != self.initial["status"] and not values.get("reason"):
            self.add_error("reason", _("Укажите причину изменения статуса."))
        return values


class ReturnForm(forms.Form):
    comment = forms.CharField(label=_("Комментарий для доработки"), widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("prefix", "return")
        super().__init__(*args, **kwargs)


class ReopenForm(ActionForm):
    pass


class AttachmentDeleteForm(ActionForm):
    pass


class DeadlineForm(forms.Form):
    deadline = forms.DateField(
        label=_("Индивидуальный срок"), required=False, widget=DateInput(),
        help_text=_("Оставьте поле пустым, чтобы использовать общий срок периода."),
    )


class ReviewFilterForm(forms.Form):
    direction = forms.ModelChoiceField(label=_("Направление"), queryset=Direction.objects.all(), required=False)
    department = forms.ModelChoiceField(label=_("Департамент"), queryset=Department.objects.all(), required=False)
    period = forms.ModelChoiceField(label=_("Период"), queryset=ReportingPeriod.objects.all(), required=False)
