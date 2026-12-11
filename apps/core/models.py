from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, router, transaction
from django.db.models import F
from django.utils.translation import gettext_lazy as _


class TimestampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class RevisionedModel(models.Model):
    revision = models.PositiveIntegerField(default=1, editable=False)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        fields = kwargs.get("update_fields")
        if self._state.adding or (fields is not None and not fields):
            return super().save(*args, **kwargs)
        if fields is not None:
            kwargs["update_fields"] = {*fields, "revision"}
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        previous_revision = self.revision
        # Advance from the stored value even for callers holding an older instance.
        self.revision = F("revision") + 1
        try:
            with transaction.atomic(using=using):
                super().save(*args, **kwargs)
                self.refresh_from_db(using=using, fields=["revision"])
        except Exception:
            self.revision = previous_revision
            raise


class SystemSettings(RevisionedModel):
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

    def __str__(self):
        return self.organization_name or str(_("Системные настройки"))


class RateLimitBucket(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    stamps = models.JSONField(default=list)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = "rate_limit_buckets"

    def __str__(self):
        return _("Лимит запросов (%(key)s)") % {"key": self.key}


class SubmissionToken(models.Model):
    actor = models.ForeignKey("accounts.User", on_delete=models.CASCADE)
    token = models.UUIDField()
    action = models.CharField(max_length=40)
    result_id = models.PositiveBigIntegerField(null=True)

    class Meta:
        db_table = "submission_tokens"
        constraints = [models.UniqueConstraint(fields=["actor", "token"], name="submission_actor_token_unique")]

    def __str__(self):
        return _("Одноразовый запрос №%(id)s (%(action)s)") % {"id": self.pk, "action": self.action}


class PrivateFileDeletion(models.Model):
    path = models.CharField(max_length=255, unique=True)
    directory = models.CharField(max_length=255)

    class Meta:
        db_table = "private_file_deletions"

    def __str__(self):
        return _("Удаление закрытого файла №%(id)s") % {"id": self.pk}


from .jobs import Job as Job  # noqa: E402 - register the queue model
