from re import sub

from django.db.models import CharField, Func, Value


def phone_digits(value):
    return sub(r"[^0-9]", "", value or "")


def register_search_functions(sender, connection, **kwargs):
    if connection.vendor == "sqlite":
        connection.connection.create_function("stratmonitor_digits", 1, phone_digits, deterministic=True)


class PhoneDigits(Func):
    function = "STRATMONITOR_DIGITS"
    output_field = CharField()

    def as_postgresql(self, compiler, connection, **extra_context):
        digits = Func(self.source_expressions[0], Value("[^0-9]"), Value(""), Value("g"),
                      function="REGEXP_REPLACE", output_field=self.output_field)
        return compiler.compile(digits.resolve_expression(compiler.query))
