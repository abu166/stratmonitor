from django import forms
from django.utils.translation import gettext_lazy as _


class ActionForm(forms.Form):
    """An action selected by its URL, with all data derived on the server."""


class DeleteForm(ActionForm):
    pass


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


class SearchForm(forms.Form):
    q = forms.CharField(label=_("Поиск"), max_length=200, required=False)
