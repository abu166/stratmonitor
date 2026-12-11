from django import forms
from django.utils.translation import gettext_lazy as _


from apps.core.forms import SubmissionForm


class MessageForm(SubmissionForm):
    body = forms.CharField(label=_("Сообщение"), max_length=4000, widget=forms.Textarea(attrs={"rows": 3}))


class MessageCursorForm(forms.Form):
    after = forms.IntegerField(min_value=0, max_value=2**63 - 1, required=False)


class ChatHistoryForm(forms.Form):
    before = forms.IntegerField(min_value=1, max_value=2**63 - 1, required=False)
