from django.apps import AppConfig


class Config(AppConfig):
    name = "apps.accounts"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in

        from .credentials import bind_credential_version

        user_logged_in.connect(bind_credential_version, dispatch_uid="accounts.bind_credential_version")
