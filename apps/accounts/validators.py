from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _


class LettersAndDigitsValidator:
    def validate(self, password, user=None):
        if not any(char.isalpha() for char in password) or not any(char.isdigit() for char in password):
            raise ValidationError(self.get_help_text(), code="password_letters_and_digits")

    def get_help_text(self):
        return _("Пароль должен содержать буквы и цифры.")
