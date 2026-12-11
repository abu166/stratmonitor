from django.core.validators import DecimalValidator

PORTABLE_DECIMAL_DIGITS = 18
DECIMAL_PLACES = 2
validate_portable_decimal = DecimalValidator(PORTABLE_DECIMAL_DIGITS, DECIMAL_PLACES)
