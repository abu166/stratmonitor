from django.apps import AppConfig


class Config(AppConfig):
    name = "apps.core"

    def ready(self):
        from django.db.backends.signals import connection_created

        from . import preflight  # noqa: F401 - register deployment checks
        from .search import register_casefold

        connection_created.connect(register_casefold, dispatch_uid="core.register_casefold")
