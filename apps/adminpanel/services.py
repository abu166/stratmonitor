from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils.translation import gettext as _

from django.db import transaction

from apps.accounts.models import Department, User
from apps.accounts.services import queue_password_link
from apps.audit.services import AuditLogger, changes_between, snapshot
from apps.core.enums import AuditAction
from apps.core.models import SystemSettings
from apps.notifications.services import notify
from apps.plan.recipients import executor_users
from apps.reports.models import ReportingPeriod
from apps.reports.obligations import assigned_events
from apps.plan.models import Event, EventAssignee, EventObserver
from apps.plan.visibility import assignment_types


@transaction.atomic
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
    if not creating and isinstance(instance, ReportingPeriod) and "submission_deadline" in changes:
        notify_period_deadline(instance)
    if isinstance(instance, User) and instance.is_active and not instance.has_usable_password():
        if creating or "is_active" in changes:
            send_password_link(request, instance)
    return instance


def notify_period_deadline(period):
    overrides = period.reports.filter(deadline_override__isnull=False).values("event_id")
    for event in assigned_events().exclude(pk__in=overrides).iterator():
        notify(executor_users(event), "DeadlineChanged", event, _(
            "Изменён срок отчёта за период %(period)s по мероприятию %(code)s. Новый срок: %(date)s."
        ) % {"period": period, "code": event.code, "date": period.submission_deadline.strftime("%d.%m.%Y")},
            mail=True, period=period)


def send_password_link(request, user):
    if not user.is_active:
        raise ValidationError(_("Активируйте учётную запись перед отправкой ссылки."))
    queue_password_link(user)
    AuditLogger.record(AuditAction.PASSWORD_LINK, user, request=request)


def check_deletable(request, instance):
    if not isinstance(instance, (User, Department)):
        return
    department_type, user_type = assignment_types()
    if isinstance(instance, User):
        if instance.pk == request.user.pk:
            raise ValidationError(_("Нельзя удалить свою учётную запись."))
        assignments = Q(assignable_type=user_type, assignable_id=instance.pk) | Q(responsible_user=instance)
        observers = Q(user=instance) | Q(added_by=instance)
        if (EventAssignee.objects.filter(assignments).exists()
                or EventObserver.objects.filter(observers).exists()
                or Event.objects.filter(created_by=instance).exists()):
            raise ValidationError(_("Учётная запись связана со стратегическим планом. Сначала переназначьте пользователя в связанных записях."))
    elif isinstance(instance, Department) and EventAssignee.objects.filter(
        assignable_type=department_type, assignable_id=instance.pk,
    ).exists():
        raise ValidationError(_("Сначала удалите назначения в мероприятиях."))


@transaction.atomic
def save_system_settings(request, data):
    values, created = SystemSettings.objects.select_for_update().get_or_create(pk=1, defaults=data)
    if created:
        AuditLogger.record(AuditAction.CREATE, values, request=request, changes=data)
        return
    changes = changes_between(snapshot(values, data), data)
    if changes:
        for field, value in data.items():
            setattr(values, field, value)
        values.save(update_fields=data.keys())
        AuditLogger.record(AuditAction.UPDATE, values, request=request, changes=changes)
