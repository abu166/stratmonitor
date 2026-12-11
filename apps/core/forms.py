import re
from uuid import uuid4

from django import forms
from django.utils.formats import get_format
from django.utils.translation import gettext_lazy as _


class ActionForm(forms.Form):
    """An action selected by its URL, with all data derived on the server."""


class DeleteForm(ActionForm):
    pass


class LocalizedDecimalField(forms.DecimalField):
    def __init__(self, **kwargs):
        super().__init__(localize=True, **kwargs)
        self.widget.attrs.setdefault("inputmode", "decimal")

    def to_python(self, value):
        if isinstance(value, str) and get_format("DECIMAL_SEPARATOR") == ",":
            value = value.strip()
            if re.fullmatch(r"[+-]?\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[,.]\d+)?", value):
                value = re.sub(r"[ \u00a0\u202f]", "", value)
        return super().to_python(value)


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


class SearchForm(forms.Form):
    q = forms.CharField(label=_("Поиск"), max_length=200, required=False)


class HiddenValue(forms.HiddenInput):
    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["attrs"].pop("id", None)
        return context


class SubmissionForm(forms.Form):
    token = forms.UUIDField(widget=HiddenValue, initial=uuid4, label=_("Ключ отправки"))
