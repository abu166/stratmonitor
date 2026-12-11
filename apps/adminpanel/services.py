from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import Department, User
from apps.accounts.services import queue_password_link
from apps.audit.services import AuditLogger, changes_between, snapshot
from apps.core.enums import AuditAction, Role
from apps.core.locking import for_update, lock_users
from apps.core.models import SystemSettings
from apps.core.revisions import check_revision
from apps.notifications.services import notify
from apps.plan.models import Event, EventAssignee, EventObserver
from apps.plan.recipients import executor_users
from apps.plan.visibility import assignment_types
from apps.reports.models import ReportingPeriod
from apps.reports.obligations import outstanding_obligations


@transaction.atomic
def save_record(request, form, before):
    creating = form.instance.pk is None
    instance = form.save(commit=False)
    fields = set(form.Meta.fields)
    if isinstance(instance, ReportingPeriod):
        fields -= {"year", "half"}
    if isinstance(instance, Department) and instance.head_user_id:
        from .forms import INELIGIBLE_HEAD

        head = for_update(User.objects.filter(pk=instance.head_user_id)).first()
        if not head or not head.is_active or head.role != Role.DEPT_HEAD or head.department_id != instance.pk:
            raise ValidationError(INELIGIBLE_HEAD)
    if hasattr(instance, "updated_at"):
        fields.add("updated_at")
    if isinstance(instance, User):
        if creating:
            instance.set_unusable_password()
        else:
            deactivated = before["is_active"] and not instance.is_active
            role_changed = before["role"] != instance.role
            if (before["is_active"] and before["role"] == Role.ADMIN
                    and (deactivated or role_changed)):
                require_another_admin(instance)
            if deactivated or role_changed:
                instance.credential_version += 1
                fields.add("credential_version")
    instance.save(update_fields=None if creating else fields)
    changes = changes_between(before, snapshot(instance, form.Meta.fields))
    if creating or changes:
        AuditLogger.record(AuditAction.CREATE if creating else AuditAction.UPDATE, instance, request=request, changes=changes)
    if not creating and isinstance(instance, User) and "role" in changes:
        AuditLogger.record(AuditAction.ROLE_CHANGED, instance, request=request, changes={"role": changes["role"]})
    if not creating and isinstance(instance, ReportingPeriod) and "submission_deadline" in changes:
        notify_period_deadline(instance)
    if (isinstance(instance, User) and instance.is_active and not instance.has_usable_password()
            and (creating or "is_active" in changes)):
        send_password_link(request, instance)
    return instance


def notify_period_deadline(period):
    for obligation in outstanding_obligations(period=period):
        if obligation.report and obligation.report.deadline_override is not None:
            continue
        event = obligation.event
        notify(executor_users(event), "DeadlineChanged", event, _(
            "Изменён срок отчёта за период %(period)s по мероприятию %(code)s. Новый срок: %(date)s."
        ) % {"period": period, "code": event.code, "date": period.submission_deadline.strftime("%d.%m.%Y")},
            mail=True, period=period)


@transaction.atomic
def send_password_link(request, user):
    if not user.is_active:
        raise ValidationError(_("Активируйте учётную запись перед отправкой ссылки."))
    advance_credential_version(user)
    queue_password_link(user, origin="web", actor=request.user)
    AuditLogger.record(AuditAction.PASSWORD_LINK, user, request=request)


def advance_credential_version(user):
    user.credential_version += 1
    user.save(update_fields=["credential_version", "updated_at"])


def revoke_sessions(request, user):
    advance_credential_version(user)
    AuditLogger.record(AuditAction.SESSIONS_REVOKED, user, request=request)


def active_admins():
    return User.objects.filter(role=Role.ADMIN, is_active=True)


def require_another_admin(user):
    if not active_admins().exclude(pk=user.pk).exists():
        raise ValidationError(_("Нельзя деактивировать, удалить или изменить роль последнего активного администратора."))


def check_deletable(request, instance):
    if not isinstance(instance, (User, Department)):
        return
    department_type, user_type = assignment_types()
    if isinstance(instance, User):
        if instance.pk == request.user.pk:
            raise ValidationError(_("Нельзя удалить свою учётную запись."))
        if instance.role == Role.ADMIN and instance.is_active:
            require_another_admin(instance)
        assignments = Q(assignable_type=user_type, assignable_id=instance.pk) | Q(responsible_user=instance)
        observers = Q(user=instance) | Q(added_by=instance)
        if (EventAssignee.objects.filter(assignments).exists()
                or EventObserver.objects.filter(observers).exists()
                or Event.objects.filter(created_by=instance).exists()):
            raise ValidationError(_(
                "Учётная запись связана со стратегическим планом. Деактивируйте её или сначала переназначьте пользователя в связанных записях."
            ))
    elif isinstance(instance, Department) and EventAssignee.objects.filter(
        assignable_type=department_type, assignable_id=instance.pk,
    ).exists():
        raise ValidationError(_("Сначала удалите назначения в мероприятиях."))


def clear_department_links(instance):
    # Django's SET_NULL collector does not advance linked records' revisions.
    metadata = {"updated_at": timezone.now(), "revision": F("revision") + 1}
    if isinstance(instance, User):
        instance.headed_departments.update(head_user=None, **metadata)
    elif isinstance(instance, Department):
        instance.users.update(department=None, **metadata)


@transaction.atomic
def save_system_settings(request, data):
    lock_users(request.user, roles=(Role.ADMIN,))
    values_data = data.copy()
    expected = values_data.pop("revision")
    values, created = for_update(SystemSettings.objects.all()).get_or_create(pk=1, defaults=values_data)
    check_revision(None if created else values, expected)
    if created:
        AuditLogger.record(AuditAction.CREATE, values, request=request, changes=values_data)
        return
    changes = changes_between(snapshot(values, values_data), values_data)
    if changes:
        for field, value in values_data.items():
            setattr(values, field, value)
        values.save(update_fields=values_data.keys())
        AuditLogger.record(AuditAction.UPDATE, values, request=request, changes=changes)
