from decimal import Decimal

from django.conf import settings

from .models import SystemSettings


def settings_defaults():
    config = settings.STRATMONITOR
    return {
        "organization_name": config.get("organization_name", "СтратМонитор"),
        "partial_weight": Decimal(str(config.get("partial_weight", 0.5))),
        "mail_optional_default": config.get("mail_optional_default", True),
        "max_upload_mb": config["max_upload_mb"],
    }


def current_settings(*, request=None):
    if request is not None and hasattr(request, "_system_settings"):
        return request._system_settings
    defaults = settings_defaults()
    values = SystemSettings.objects.filter(pk=1).first() or SystemSettings(**defaults)
    values.max_upload_mb = min(values.max_upload_mb, defaults["max_upload_mb"])
    if request is not None:
        request._system_settings = values
    return values
