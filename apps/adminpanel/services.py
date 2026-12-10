from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from apps.accounts.models import Department, User
from apps.accounts.services import queue_password_link
from apps.audit.services import AuditLogger, changes_between, snapshot
from apps.core.enums import AuditAction
from apps.plan.models import EventAssignee
from apps.plan.visibility import assignment_types


def save_record(request, form, before):
    creating = form.instance.pk is None
    instance = form.save(commit=False)
    if creating and isinstance(instance, User):
        instance.set_unusable_password()
    instance.save()
    changes = changes_between(before, snapshot(instance, form.Meta.fields))
    if creating or changes:
        AuditLogger.record(AuditAction.CREATE if creating else AuditAction.UPDATE, instance, request=request, changes=changes)
    if not creating and isinstance(instance, User) and "role" in changes:
        AuditLogger.record(AuditAction.ROLE_CHANGED, instance, request=request, changes={"role": changes["role"]})
    if isinstance(instance, User) and instance.is_active and not instance.has_usable_password():
        if creating or "is_active" in changes:
            send_password_link(request, instance)
    return instance


def send_password_link(request, user):
    if not user.is_active:
        raise ValidationError(_("Активируйте учётную запись перед отправкой ссылки."))
    queue_password_link(user, request)
    AuditLogger.record(AuditAction.PASSWORD_LINK, user, request=request)


def check_deletable(request, instance):
    if isinstance(instance, (User, Department)):
        if isinstance(instance, User) and instance.pk == request.user.pk:
            raise ValidationError(_("Нельзя удалить свою учётную запись."))
        department_type, user_type = assignment_types()
        target = department_type if isinstance(instance, Department) else user_type
        if EventAssignee.objects.filter(assignable_type=target, assignable_id=instance.pk).exists():
            raise ValidationError(_("Сначала удалите назначения в мероприятиях."))
