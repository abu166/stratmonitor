from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _


class TimestampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SystemSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    organization_name = models.CharField(_("Название организации"), max_length=200)
    partial_weight = models.DecimalField(
        _("Вес частичного исполнения"), max_digits=4, decimal_places=3,
        validators=[MinValueValidator(Decimal(0)), MaxValueValidator(Decimal(1))],
    )
    mail_optional_default = models.BooleanField(_("Получать необязательные письма по умолчанию"))
    max_upload_mb = models.PositiveIntegerField(_("Максимальный размер документа, МБ"),
                                                validators=[MinValueValidator(1)])

    class Meta:
        db_table = "system_settings"
        constraints = [
            models.CheckConstraint(condition=models.Q(pk=1), name="system_settings_singleton"),
            models.CheckConstraint(condition=models.Q(partial_weight__range=(0, 1)), name="system_settings_weight"),
            models.CheckConstraint(condition=models.Q(max_upload_mb__gte=1), name="system_settings_upload_limit"),
        ]


class RateLimitBucket(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    stamps = models.JSONField(default=list)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = "rate_limit_buckets"


from .jobs import Job  # noqa: E402,F401 - register the queue model
