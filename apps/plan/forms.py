from django import forms
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Department, User
from apps.core.enums import UNASSESSED_LABEL, ExecutionStatus, Role
from apps.core.forms import DateInput, LocalizedDecimalField, SearchForm
from apps.core.revisions import RevisionForm, RevisionModelForm
from apps.reports.form_fields import PeriodChoiceField
from apps.reports.models import ReportingPeriod

from .models import Direction, Event, EventAssignee, StrategicPlan, validate_live_code


class PlanForm(forms.ModelForm):
    class Meta:
        model = StrategicPlan
        fields = ("title", "year_from", "year_to", "approval_ref", "approved_at", "is_active")
        widgets = {"approved_at": DateInput}


class DirectionForm(forms.ModelForm):
    class Meta:
        model = Direction
        fields = ("strategic_plan", "number", "title", "description", "color")
        widgets = {"color": forms.TextInput(attrs={"type": "color"})}


class EventForm(RevisionModelForm):
    observers = forms.ModelMultipleChoiceField(
        queryset=User.objects.none(), required=False, label=_("Наблюдатели"),
        help_text=_("Выберите одного или нескольких пользователей."),
    )

    class Meta:
        model = Event
        fields = ("direction", "code", "title", "description", "target_type", "target_value",
                  "unit", "target_year", "deadline")
        widgets = {"deadline": DateInput}
        field_classes = {"target_value": LocalizedDecimalField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        observed = self.instance.observers.values_list("user_id", flat=True) if self.instance.pk else []
        self.fields["observers"].queryset = User.objects.filter(Q(is_active=True) | Q(pk__in=observed))
        self.initial["observers"] = list(observed)

    def clean_code(self):
        code = self.cleaned_data["code"]
        if self.instance._state.adding or code != self.instance.code:
            validate_live_code(code)
        return code

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("direction") and cleaned.get("code") and Event.objects.filter(
            strategic_plan_id=cleaned["direction"].strategic_plan_id, code=cleaned["code"],
        ).exclude(pk=self.instance.pk).exists():
            self.add_error("code", _("Мероприятие с таким кодом уже существует в этом плане."))
        return cleaned


class AssignmentForm(forms.Form):
    department = forms.ModelChoiceField(queryset=Department.objects.all(), required=False, label=_("Департамент"))
    official = forms.ModelChoiceField(
        queryset=User.objects.filter(role=Role.OFFICIAL), required=False, label=_("Должностное лицо"),
    )
    responsible_user = forms.ModelChoiceField(
        queryset=User.objects.filter(role=Role.STAFF), required=False, label=_("Ответственный сотрудник"),
    )
    is_lead = forms.BooleanField(required=False, label=_("Главный исполнитель"),
                                 help_text=_("Без отметки назначается соисполнитель."))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in ("official", "responsible_user"):
            self.fields[field].queryset = self.fields[field].queryset.filter(
                Q(is_active=True) | Q(pk=self.initial.get(field)),
            )

    def clean(self):
        cleaned = super().clean()
        department = cleaned.get("department")
        official = cleaned.get("official")
        responsible = cleaned.get("responsible_user")
        if bool(department) == bool(official):
            raise forms.ValidationError(_("Выберите один департамент или одно должностное лицо."))
        if responsible and (not department or responsible.department_id != department.pk):
            self.add_error("responsible_user", _("Выберите сотрудника назначенного департамента."))
        return cleaned


class BaseAssignmentFormSet(forms.BaseFormSet):
    deletion_widget = forms.CheckboxInput

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        selected = self.selection
        if sum(row["is_lead"] for row in selected) != 1:
            raise forms.ValidationError(_("Укажите ровно одного главного исполнителя."))
        targets = {(bool(row["department"]), (row["department"] or row["official"]).pk) for row in selected}
        if len(targets) != len(selected):
            raise forms.ValidationError(_("Уберите повторяющихся исполнителей."))

    @property
    def selection(self):
        return [form.cleaned_data for form in self.forms if form.cleaned_data and not self._should_delete_form(form)]

    def add_fields(self, form, index):
        super().add_fields(form, index)
        form.fields["DELETE"].label = _("Убрать назначение")


AssignmentFormSet = forms.formset_factory(
    AssignmentForm, formset=BaseAssignmentFormSet, can_delete=True, extra=1, validate_max=True,
)


class ResponsibleForm(forms.ModelForm):
    revision = RevisionForm.base_fields["revision"]
    class Meta:
        model = EventAssignee
        fields = ("responsible_user",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["revision"] = self.instance.event.revision
        self.fields["responsible_user"].queryset = User.objects.filter(
            role=Role.STAFF, department_id=self.instance.assignable_id,
        ).filter(Q(is_active=True) | Q(pk=self.instance.responsible_user_id))


class EventFilterForm(SearchForm):
    SORTS = (
        ("code", _("Код, по возрастанию")), ("-code", _("Код, по убыванию")),
        ("title", _("Название, А–Я")), ("-title", _("Название, Я–А")),
        ("deadline", _("Срок мероприятия, ближайшие сначала")), ("-deadline", _("Срок мероприятия, дальние сначала")),
        ("direction__number", _("По направлению")), ("target_year", _("Год, по возрастанию")),
        ("-target_year", _("Год, по убыванию")), ("current_status", _("По статусу")),
    )
    direction = forms.ModelChoiceField(queryset=Direction.objects.none(), required=False, label=_("Направление"))
    department = forms.ModelChoiceField(queryset=Department.objects.none(), required=False, label=_("Департамент"))
    executor = forms.ModelChoiceField(queryset=User.objects.none(), required=False, label=_("Исполнитель"))
    status = forms.ChoiceField(
        choices=[("", _("Все статусы")), ("unassessed", UNASSESSED_LABEL), *ExecutionStatus.choices],
        required=False, label=_("Статус исполнения"),
    )
    period = PeriodChoiceField(queryset=ReportingPeriod.objects.all(), required=False, label=_("Отчётный период"))
    dashboard_scope = forms.BooleanField(required=False, widget=forms.HiddenInput)
    saved_unassessed = forms.BooleanField(required=False, widget=forms.HiddenInput)
    plan_year = forms.IntegerField(required=False, min_value=1, max_value=9999, label=_("Год плана"))
    year = forms.IntegerField(required=False, min_value=1, max_value=9999, label=_("Целевой год"))
    overdue = forms.BooleanField(required=False, label=_("Просрочено"))
    due_this_week = forms.BooleanField(required=False, label=_("Срок на этой неделе"))
    sort = forms.ChoiceField(choices=SORTS, required=False, label=_("Сортировка"))

    def __init__(self, *args, events, current_period, **kwargs):
        super().__init__(*args, **kwargs)
        from .visibility import assignment_types

        department_type, user_type = assignment_types()
        assignees = EventAssignee.objects.filter(event__in=events)
        self.fields["direction"].queryset = Direction.objects.filter(pk__in=events.values("direction_id"))
        self.fields["department"].queryset = Department.objects.filter(pk__in=assignees.filter(
            assignable_type=department_type,
        ).values("assignable_id"))
        self.fields["executor"].queryset = User.objects.filter(
            Q(pk__in=assignees.filter(assignable_type=user_type).values("assignable_id"))
            | Q(pk__in=assignees.values("responsible_user_id"))
        )
        self.fields["period"].empty_label = _("Текущий период")
        if not current_period and not (self.is_bound and self.data.get("period")):
            self.fields["overdue"].label = _("Просрочен срок мероприятия")
            self.fields["due_this_week"].label = _("Срок мероприятия на этой неделе")
        if current_period:
            self.fields["period"].empty_label = _("Текущий период · %(period)s") % {"period": current_period.option_label}
