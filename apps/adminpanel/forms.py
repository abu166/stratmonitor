from django import forms
from django.conf import settings
from django.core.validators import MaxValueValidator
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Department, User
from apps.contacts.models import ImportantContact
from apps.core.enums import PERIOD_MONTHS, AuditAction, Role
from apps.core.forms import DateInput, LocalizedDecimalField
from apps.core.models import SystemSettings
from apps.core.revisions import RevisionForm, RevisionModelForm
from apps.plan.models import EventAssignee
from apps.plan.visibility import assignment_types
from apps.reports.models import IMMUTABLE_PERIOD, ReportingPeriod


class UserForm(RevisionModelForm):
    class Meta:
        model = User
        fields = ("email", "last_name", "first_name", "patronymic", "role", "department",
                  "position", "phone_mobile", "phone_internal", "is_active")
        labels = {"first_name": _("Имя"), "last_name": _("Фамилия")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("first_name", "last_name"):
            self.fields[name].required = True

    def clean_email(self):
        return User.objects.normalize_email(self.cleaned_data["email"])

    def clean(self):
        cleaned = super().clean()
        if not self.instance.pk or "role" not in cleaned or "department" not in cleaned:
            return cleaned
        department = cleaned["department"]
        role = cleaned["role"]
        department_type, user_type = assignment_types()
        assignments = EventAssignee.objects.filter(event__deleted_at__isnull=True)
        if role != Role.OFFICIAL and assignments.filter(assignable_type=user_type, assignable_id=self.instance.pk).exists():
            self.add_error("role", _("Сначала снимите назначения пользователя как должностного лица."))
        responsible = assignments.filter(assignable_type=department_type, responsible_user=self.instance)
        if role == Role.STAFF and department:
            responsible = responsible.exclude(assignable_id=department.pk)
        if responsible.exists():
            self.show_responsible_guidance = True
            self.add_error("department", _(
                "Сначала смените ответственного в назначенных мероприятиях. Это может сделать руководитель департамента или ДСК."
            ))
        for headed in self.instance.headed_departments.all():
            if role != Role.DEPT_HEAD or headed != department or not cleaned.get("is_active"):
                self.add_error("department", _("Сначала смените руководителя в карточке департамента."))
                break
        return cleaned


INELIGIBLE_HEAD = _("Пользователь больше не может быть руководителем этого департамента")


class DepartmentForm(RevisionModelForm):
    class Meta:
        model = Department
        fields = ("name", "short_name", "landline", "room", "email", "head_user", "is_active")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["head_user"].queryset = User.objects.filter(
            role=Role.DEPT_HEAD, department_id=self.instance.pk, is_active=True,
        ) if self.instance.pk else User.objects.none()
        self.fields["head_user"].error_messages["invalid_choice"] = INELIGIBLE_HEAD
        self.fields["head_user"].help_text = _("Выберите руководителя из пользователей этого департамента.")


class PeriodForm(RevisionModelForm):
    class Meta:
        model = ReportingPeriod
        fields = ("year", "half", "submission_opens_on", "submission_deadline")
        widgets = {"submission_opens_on": DateInput, "submission_deadline": DateInput}


    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["half"].choices = [("", _("Выберите период")), *PERIOD_MONTHS.items()]
        if self.instance.pk:
            for field in ("year", "half"):
                self.fields[field].disabled = True
                self.fields[field].help_text = IMMUTABLE_PERIOD

    def clean(self):
        cleaned = super().clean()
        if self.instance.pk and any(
            self.add_prefix(field) in self.data
            and self.data[self.add_prefix(field)] != str(getattr(self.instance, field))
            for field in ("year", "half")
        ):
            raise forms.ValidationError(IMMUTABLE_PERIOD)
        return cleaned


class ClosePeriodForm(RevisionForm):
    pass


class ReopenPeriodForm(RevisionForm):
    pass


class RevokeSessionsForm(RevisionForm):
    pass


class ImportantContactForm(forms.ModelForm):
    class Meta:
        model = ImportantContact
        fields = ("title", "phone", "note", "sort")


class AuditFilterForm(forms.Form):
    user = forms.ModelChoiceField(queryset=User.objects.all(), required=False, label=_("Пользователь"))
    action = forms.ChoiceField(choices=[("", _("Все действия")), *AuditAction.choices],
                               required=False, label=_("Действие"))
    date_from = forms.DateField(required=False, label=_("Дата с"), widget=DateInput)
    date_to = forms.DateField(required=False, label=_("Дата по"), widget=DateInput)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("date_from") and cleaned.get("date_to") and cleaned["date_from"] > cleaned["date_to"]:
            self.add_error("date_to", _("Дата окончания должна быть не раньше даты начала."))
        return cleaned


class SystemSettingsForm(RevisionModelForm):
    class Meta:
        model = SystemSettings
        fields = ("organization_name", "partial_weight", "mail_optional_default", "max_upload_mb")
        field_classes = {"partial_weight": LocalizedDecimalField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        limit = settings.STRATMONITOR["max_upload_mb"]
        field = self.fields["max_upload_mb"]
        field.max_value = limit
        field.validators.append(MaxValueValidator(limit))
        field.help_text = _("Верхняя граница: %(limit)s МБ.") % {"limit": limit}
        self.fields["partial_weight"].help_text = _(
            "При весе 0,5 частично исполненное мероприятие учитывается как половина исполненного."
        )
