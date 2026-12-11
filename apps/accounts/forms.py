from django import forms
from django.contrib.auth.forms import AuthenticationForm, SetPasswordForm
from django.utils.translation import gettext_lazy as _

from apps.core.forms import ActionForm
from apps.core.revisions import RevisionForm, RevisionModelForm
from apps.core.system_settings import current_settings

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


    def save(self, commit=True):
        user = super().save(commit=False)
        if commit:
            user.save(update_fields=["password", "updated_at"])
        return user


class PasswordLinkForm(RevisionForm):
    pass


class SignOutForm(ActionForm):
    pass


class MailPreferenceForm(RevisionModelForm):
    mail_optional = forms.BooleanField(label=_("Получать необязательные письма"), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.mail_optional is None:
            self.initial["mail_optional"] = current_settings().mail_optional_default

    class Meta:
        model = User
        fields = ("mail_optional", "show_mobile_in_contacts")


class PasswordLinkRequestForm(forms.Form):
    email = forms.EmailField(
        label=_("Электронная почта"), widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
