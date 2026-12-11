from datetime import date

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.core.forms import SubmissionForm
from apps.core.revisions import RevisionForm, RevisionModelForm

from .models import PersonalEvent


class MonthForm(forms.Form):
    month = forms.RegexField(r"^[0-9]{4}-[0-9]{2}\Z", required=False, label=_("Месяц"))

    def clean_month(self):
        value = self.cleaned_data["month"]
        if value:
            try:
                return date.fromisoformat(f"{value}-01")
            except ValueError as error:
                raise forms.ValidationError(_("Укажите корректный месяц.")) from error
        return None


class LocalDateTimeInput(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self):
        super().__init__(format="%Y-%m-%dT%H:%M")


class PersonalEventForm(forms.ModelForm):
    class Meta:
        model = PersonalEvent
        fields = ("title", "notes", "starts_at", "ends_at", "remind_at")
        labels = {
            "title": _("Название"), "notes": _("Заметки"), "starts_at": _("Начало"),
            "ends_at": _("Окончание"), "remind_at": _("Напомнить"),
        }
        widgets = {field: LocalDateTimeInput() for field in ("starts_at", "ends_at", "remind_at")}

    def clean(self):
        values = super().clean()
        start, end = values.get("starts_at"), values.get("ends_at")
        if start and end and end < start:
            self.add_error("ends_at", _("Окончание должно быть не раньше начала."))
        return values


class PersonalEventCreateForm(PersonalEventForm):
    token = SubmissionForm.base_fields["token"]


class PersonalEventEditForm(PersonalEventForm, RevisionModelForm):
    pass


class PersonalEventDeleteForm(RevisionForm):
    pass
