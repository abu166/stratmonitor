from django.db.models import CharField, Func, Value
from django.db.models.functions import Lower


def register_casefold(sender, connection, **kwargs):
    if connection.vendor == "sqlite":
        connection.connection.create_function(
            "stratmonitor_casefold", 1, lambda value: (value or "").casefold(), deterministic=True,
        )


class FoldedText(Func):
    function = "STRATMONITOR_CASEFOLD"
    output_field = CharField()

    def as_postgresql(self, compiler, connection, **extra_context):
        # Preserve Cyrillic matching even in PostgreSQL databases using the C locale.
        cyrillic = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯӘҒҚҢӨҰҮҺІ"
        translated = Lower(Func(self.source_expressions[0], Value(cyrillic), Value(cyrillic.lower()),
                                function="TRANSLATE", output_field=self.output_field))
        return compiler.compile(translated.resolve_expression(compiler.query))
