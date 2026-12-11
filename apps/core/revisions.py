from django import forms
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.utils.translation import gettext_lazy as _

from .forms import HiddenValue

class RevisionConflict(ValidationError):
    message = _("Запись изменилась, пока вы её редактировали. Обновите страницу и проверьте актуальные данные.")

    def __init__(self):
        super().__init__(self.message)


class RevisionForm(forms.Form):
    revision = forms.IntegerField(min_value=0, max_value=2**31 - 1, widget=HiddenValue, label=_("Версия записи"))

    def __init__(self, *args, revision=0, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.setdefault("revision", revision)


class RevisionModelForm(forms.ModelForm):
    revision = RevisionForm.base_fields["revision"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["revision"] = 0 if self.instance._state.adding else self.instance.revision
        if self.instance._state.adding:
            self.fields["revision"].required = False


def check_revision(instance, expected):
    current = instance.revision if instance is not None else 0
    if expected != current:
        raise RevisionConflict


def show_conflict(request, form, error):
    if isinstance(error, RevisionConflict) and (
        not request.accepts("text/html") or request.content_type == "application/json"
        or request.get_preferred_type(["text/html", "application/json"]) == "application/json"
    ):
        return JsonResponse({"error": error.messages[0]}, status=409)
    form.add_error(None, error)
