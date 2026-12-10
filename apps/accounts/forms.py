from django import forms
from django.contrib.auth.forms import AuthenticationForm, SetPasswordForm
from django.utils.translation import gettext_lazy as _

from apps.core.forms import ActionForm

from .models import User, UserManager


class EmailLoginForm(AuthenticationForm):
    username = forms.EmailField(label=_("Электронная почта"), widget=forms.EmailInput(attrs={
        "autofocus": True, "autocomplete": "email",
    }))
    password = forms.CharField(label=_("Пароль"), strip=False, widget=forms.PasswordInput(attrs={
        "autocomplete": "current-password",
    }))
    error_messages = {
        "invalid_login": _("Неверная электронная почта или пароль."),
        "inactive": _("Эта учётная запись отключена."),
    }

    def clean_username(self):
        return UserManager.normalize_email(self.cleaned_data["username"])


class PasswordSetupForm(SetPasswordForm):
    new_password1 = forms.CharField(label=_("Новый пароль"), strip=False, widget=forms.PasswordInput(attrs={
        "autocomplete": "new-password",
    }))
    new_password2 = forms.CharField(label=_("Повторите новый пароль"), strip=False, widget=forms.PasswordInput(attrs={
        "autocomplete": "new-password",
    }))

    def __init__(self, *args, **kwargs):
        from django.contrib.auth.password_validation import password_validators_help_text_html

        super().__init__(*args, **kwargs)
        self.fields["new_password1"].help_text = password_validators_help_text_html()


class PasswordLinkForm(ActionForm):
    pass


class SignOutForm(ActionForm):
    pass


class MailPreferenceForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("mail_optional",)
