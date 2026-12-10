from re import sub

from django.db.models import CharField, Func, Value
from django.db.models.functions import Lower


def phone_digits(value):
    return sub(r"[^0-9]", "", value or "")


def register_search_functions(sender, connection, **kwargs):
    if connection.vendor == "sqlite":
        connection.connection.create_function(
            "stratmonitor_casefold", 1, lambda value: (value or "").casefold(), deterministic=True,
        )
        connection.connection.create_function("stratmonitor_digits", 1, phone_digits, deterministic=True)


class FoldedText(Func):
    function = "STRATMONITOR_CASEFOLD"
    output_field = CharField()

    def as_postgresql(self, compiler, connection, **extra_context):
        # Preserve Cyrillic matching even in PostgreSQL databases using the C locale.
        cyrillic = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯӘҒҚҢӨҰҮҺІ"
        translated = Lower(Func(self.source_expressions[0], Value(cyrillic), Value(cyrillic.lower()),
                                function="TRANSLATE", output_field=self.output_field))
        return compiler.compile(translated.resolve_expression(compiler.query))


class PhoneDigits(Func):
    function = "STRATMONITOR_DIGITS"
    output_field = CharField()

    def as_postgresql(self, compiler, connection, **extra_context):
        digits = Func(self.source_expressions[0], Value("[^0-9]"), Value(""), Value("g"),
                      function="REGEXP_REPLACE", output_field=self.output_field)
        return compiler.compile(digits.resolve_expression(compiler.query))
