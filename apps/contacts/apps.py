from django.apps import AppConfig


class Config(AppConfig):
    name = "apps.contacts"

    def ready(self):
        from django.db.backends.signals import connection_created

        from .search import register_search_functions

        connection_created.connect(register_search_functions)
