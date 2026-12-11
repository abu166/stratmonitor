from django.core.exceptions import PermissionDenied
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.enums import AuditAction

from .presentation import audit_value


SUBJECT_LABELS = {
    "user": _("Пользователь"),
    "department": _("Департамент"),
    "strategicplan": _("Стратегический план"),
    "direction": _("Направление"),
    "event": _("Мероприятие"),
    "reportingperiod": _("Отчётный период"),
    "eventreport": _("Отчёт"),
    "attachment": _("Подтверждающий документ"),
    "importantcontact": _("Важный номер"),
    "export": _("Выгрузка"),
    "importbatch": _("Импорт"),
    "systemsettings": _("Системные настройки"),
}


def immutable(*args, **kwargs):
    raise PermissionDenied(_("Записи журнала доступны только для чтения."))


class AuditQuerySet(models.QuerySet):
    update = bulk_update = delete = _raw_delete = immutable

    def bulk_create(self, objs, **kwargs):
        if kwargs.get("update_conflicts"):
            immutable()
        return super().bulk_create(objs, **kwargs)


class AuditLog(models.Model):
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True)
    action = models.CharField(max_length=80)
    subject_type = models.CharField(max_length=80)
    subject_id = models.CharField(max_length=100)
    changes = models.JSONField(default=dict, encoder=DjangoJSONEncoder)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    objects = AuditQuerySet.as_manager()

    class Meta:
        db_table = "audit_logs"
        constraints = [
            models.CheckConstraint(condition=models.Q(action__in=AuditAction.values), name="audit_valid_action"),
        ]
        default_manager_name = base_manager_name = "objects"
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(fields=["subject_type", "subject_id", "-created_at"], name="audit_subject"),
            models.Index(fields=["-created_at", "-id"], name="audit_recent"),
            models.Index(fields=["action", "-created_at", "-id"], name="audit_action_recent"),
        ]

    delete = immutable

    def __str__(self):
        return _("Запись журнала №%(id)s — %(action)s") % {"id": self.pk, "action": self.get_action_display()}

    def save(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("force_update") or kwargs.get("update_fields") is not None:
            immutable()
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def save_base(self, *, raw=False, force_insert=False, force_update=False, using=None, update_fields=None):
        if not self._state.adding or force_update or update_fields is not None:
            immutable()
        return super().save_base(raw=raw, force_insert=True, using=using)

    @property
    def localized_changes(self):
        return audit_value(self.changes)

    def get_action_display(self):
        return dict(AuditAction.choices).get(self.action, _("Неизвестное действие"))

    def get_subject_type_display(self):
        return SUBJECT_LABELS.get(self.subject_type, _("Запись"))


class EventAuditLink(models.Model):
    event = models.ForeignKey("plan.Event", on_delete=models.CASCADE)
    audit = models.ForeignKey(AuditLog, on_delete=models.PROTECT)
    created_at = models.DateTimeField()

    class Meta:
        db_table = "event_audit_links"
        constraints = [
            models.UniqueConstraint(fields=["event", "audit"], name="event_audit_unique"),
        ]
        indexes = [
            models.Index(fields=["event", "-created_at", "-audit"], name="event_audit_recent"),
        ]

    def __str__(self):
        return _("Мероприятие №%(event)s · запись журнала №%(audit)s") % {
            "event": self.event_id, "audit": self.audit_id,
        }
