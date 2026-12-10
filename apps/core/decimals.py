from django.core.validators import DecimalValidator

# SQLite's DecimalField conversion and Excel's numeric cells preserve 15 digits.
PORTABLE_DECIMAL_DIGITS = 15
DECIMAL_PLACES = 2
validate_portable_decimal = DecimalValidator(PORTABLE_DECIMAL_DIGITS, DECIMAL_PLACES)
