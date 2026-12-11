import re
from uuid import uuid4

from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, router, transaction
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.core.decimals import validate_portable_decimal
from apps.core.enums import Role, TargetType
from apps.core.locking import for_update, lock_rows
from apps.core.revisions import RevisionConflict
from apps.core.models import RevisionedModel, TimestampedModel

from .visibility import EventQuerySet, assignment_types

HEX_COLOR = re.compile(r"\A#[0-9a-fA-F]{6}\Z")
YEAR_VALIDATORS = [MinValueValidator(1), MaxValueValidator(9999)]
ARCHIVED_CODE_PREFIX = "~archived:"


def validate_live_code(code):
    if code.startswith(ARCHIVED_CODE_PREFIX):
        raise ValidationError(_("Этот префикс кода зарезервирован для архива."))


class StrategicPlan(models.Model):
    title = models.CharField(_("Название"), max_length=255)
    year_from = models.PositiveSmallIntegerField(_("Начальный год"), validators=YEAR_VALIDATORS)
    year_to = models.PositiveSmallIntegerField(_("Конечный год"), validators=YEAR_VALIDATORS)
    approval_ref = models.CharField(_("Номер приказа"), max_length=100)
    approved_at = models.DateField(_("Дата утверждения"))
    is_active = models.BooleanField(_("Действующий"), default=True)

    class Meta:
        db_table = "strategic_plans"
        ordering = ("-year_from", "title", "pk")
        constraints = [models.CheckConstraint(
            condition=Q(year_from__gte=1, year_to__lte=9999, year_to__gte=F("year_from")),
            name="plan_year_order",
        )]

    def __str__(self):
        return self.title

    def clean(self):
        if self.year_from and self.year_to and self.year_from > self.year_to:
            raise ValidationError({"year_to": _("Конечный год должен быть не раньше начального.")})


class DirectionQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if {"strategic_plan", "strategic_plan_id"} & kwargs.keys():
            raise ValueError("Use Direction.save() to move a direction.")
        return super().update(**kwargs)

    def bulk_create(self, objs, **kwargs):
        if kwargs.get("update_conflicts") and {
            "strategic_plan", "strategic_plan_id",
        }.intersection(kwargs.get("update_fields") or ()):
            raise ValueError("Use Direction.save() to move a direction.")
        return super().bulk_create(objs, **kwargs)


class Direction(models.Model):
    strategic_plan = models.ForeignKey(StrategicPlan, on_delete=models.PROTECT, verbose_name=_("Стратегический план"))
    number = models.PositiveSmallIntegerField(_("Номер"), validators=[MinValueValidator(1), MaxValueValidator(5)])
    title = models.CharField(_("Название"), max_length=255)
    description = models.TextField(_("Описание"), blank=True)
    color = models.CharField(_("Цвет"), max_length=7, validators=[
        RegexValidator(HEX_COLOR, _("Укажите цвет в формате #RRGGBB.")),
    ])
    objects = DirectionQuerySet.as_manager()

    class Meta:
        db_table = "directions"
        ordering = ("number", "pk")
        constraints = [
            models.UniqueConstraint(fields=["strategic_plan", "number"], name="direction_plan_number_unique"),
            models.CheckConstraint(condition=Q(number__range=(1, 5)), name="direction_number_range"),
        ]

    def __str__(self):
        return f"{self.number}. {self.title}"

    def save(self, *args, **kwargs):
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            lock_directions({self.pk} if self.pk else set(), using=using,
                            plan_ids={self.strategic_plan_id})
            if self.pk:
                self.validate_plan_change(using)
            return super().save(*args, **kwargs)

    @property
    def badge_color(self):
        return self.color if HEX_COLOR.fullmatch(self.color) else "#2E75B6"

    def validate_plan_change(self, using=None):
        if self.pk and self.event_set.using(using).exclude(strategic_plan_id=self.strategic_plan_id).exists():
            raise ValidationError({"strategic_plan": _("Направление с мероприятиями нельзя перенести в другой план.")})

    def clean(self):
        self.validate_plan_change()


def lock_directions(direction_ids, *, using=None, plan_ids=()):
    directions = Direction.objects.using(using).filter(pk__in=direction_ids)
    expected = dict(directions.values_list("pk", "strategic_plan_id"))
    rows = lock_rows(
        StrategicPlan.objects.using(using).filter(pk__in={*plan_ids, *expected.values()}),
        directions,
    )[Direction]
    if expected != {pk: row.strategic_plan_id for pk, row in rows.items()}:
        raise RevisionConflict
    return rows


class Event(TimestampedModel, RevisionedModel):
    direction = models.ForeignKey(Direction, on_delete=models.PROTECT, verbose_name=_("Направление"))
    strategic_plan = models.ForeignKey(StrategicPlan, on_delete=models.PROTECT, editable=False)
    code = models.CharField(_("Код"), max_length=50)
    title = models.CharField(_("Название"), max_length=255)
    description = models.TextField(_("Описание"), blank=True)
    target_type = models.CharField(_("Тип цели"), max_length=8, choices=TargetType)
    target_value = models.DecimalField(_("Целевое значение"), max_digits=18, decimal_places=2, null=True, blank=True,
                                       validators=[validate_portable_decimal])
    unit = models.CharField(_("Единица измерения"), max_length=40, null=True, blank=True)  # noqa: DJ001 - nullable per SPEC §3.
    target_year = models.PositiveSmallIntegerField(_("Целевой год"), validators=YEAR_VALIDATORS)
    deadline = models.DateField(_("Срок мероприятия"))
    created_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, editable=False)
    deleted_at = models.DateTimeField(null=True, blank=True, editable=False)
    archived_code = models.CharField(max_length=50, null=True, editable=False)  # noqa: DJ001 - NULL identifies live events in the archive constraint.
    objects = EventQuerySet.as_manager()

    class Meta:
        db_table = "events"
        indexes = [models.Index(fields=["deadline"], condition=Q(deleted_at__isnull=True), name="live_event_deadline")]
        ordering = ("code", "pk")
        constraints = [
            models.UniqueConstraint(fields=["strategic_plan", "code"], name="event_plan_code_unique"),
            models.CheckConstraint(
                condition=Q(deleted_at__isnull=True, archived_code__isnull=True)
                | Q(deleted_at__isnull=False, archived_code__isnull=False, code__startswith=ARCHIVED_CODE_PREFIX),
                name="event_archive_code_valid",
            ),
            models.CheckConstraint(condition=Q(target_type__in=TargetType.values), name="event_valid_target_type"),
            models.CheckConstraint(condition=Q(target_year__range=(1, 9999)), name="event_target_year_range"),
            models.CheckConstraint(
                condition=~Q(target_type=TargetType.BINARY) | Q(target_value__isnull=True),
                name="event_binary_target_empty",
            ),
        ]

    @property
    def is_binary(self):
        return self.target_type == TargetType.BINARY

    def clean(self):
        if self.is_binary and self.target_value is not None:
            raise ValidationError({"target_value": _("Для цели «Выполнено / не выполнено» оставьте значение пустым.")})

        self.validate_target_type()

    def validate_target_type(self, using=None, *, previous_type=None, target_type=None, has_actual=None):
        if not self.pk:
            return
        if previous_type is None:
            previous_type = type(self).objects.using(using).filter(pk=self.pk).values_list("target_type", flat=True).first()
        if previous_type == (target_type or self.target_type):
            return
        if has_actual is None:
            has_actual = self.reports.using(using).filter(
                Q(actual_value__isnull=False) | Q(actual_binary__isnull=False),
            ).exists()
        if has_actual:
            raise ValidationError({"target_type": _("Тип цели нельзя изменить после ввода фактических значений.")})

    def archive_code(self, using, original_code):
        self.archived_code = original_code
        codes = type(self).objects.using(using).filter(strategic_plan_id=self.strategic_plan_id)
        while True:
            self.code = f"{ARCHIVED_CODE_PREFIX}{uuid4().hex}"
            if not codes.filter(code=self.code).exists():
                break

    def save(self, *args, **kwargs):
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            fields = kwargs.get("update_fields")
            if fields is None or {"direction", "direction_id"}.intersection(fields):
                directions = lock_directions({self.direction_id}, using=using)
                if self.direction_id not in directions:
                    raise Direction.DoesNotExist
                self.strategic_plan_id = directions[self.direction_id].strategic_plan_id
                if fields is not None:
                    kwargs["update_fields"] = {*fields, "strategic_plan"}
            elif {"strategic_plan", "strategic_plan_id"}.intersection(fields):
                raise ValueError("Change the event direction to change its plan.")

            if fields is None or {"target_type", "target_value", "deleted_at", "archived_code", "code"}.intersection(fields):
                previous = for_update(type(self).objects.using(using).filter(pk=self.pk)).first() if self.pk else None
                if previous and (fields is None or "target_type" in fields):
                    self.validate_target_type(using, previous_type=previous.target_type)
                if self.target_value is not None and (fields is None or "target_value" in fields):
                    value = self._meta.get_field("target_value").to_python(self.target_value)
                    if not previous or previous.target_value != value:
                        validate_portable_decimal(value)
                if self.deleted_at is not None and (fields is None or "deleted_at" in fields):
                    if previous and previous.archived_code is not None:
                        self.code, self.archived_code = previous.code, previous.archived_code
                    else:
                        self.archive_code(using, previous.code if previous else self.code)
                    if fields is not None:
                        kwargs["update_fields"] = {*kwargs["update_fields"], "code", "archived_code"}
                elif (fields is None or "code" in fields) and (previous is None or self.code != previous.code):
                    validate_live_code(self.code)
            return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} · {self.title}"


class EventAssignee(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="assignees")
    assignable_type = models.ForeignKey("contenttypes.ContentType", on_delete=models.PROTECT)
    assignable_id = models.PositiveBigIntegerField()
    assignable = GenericForeignKey("assignable_type", "assignable_id")
    is_lead = models.BooleanField(_("Главный исполнитель"), default=False)
    responsible_user = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, null=True, blank=True,
        related_name="responsible_assignments", verbose_name=_("Ответственный сотрудник"),
    )

    class Meta:
        db_table = "event_assignees"
        constraints = [
            models.UniqueConstraint(
                fields=["event", "assignable_type", "assignable_id"], name="event_assignment_unique",
            ),
            models.UniqueConstraint(fields=["event"], condition=Q(is_lead=True), name="event_at_most_one_lead"),
        ]
        indexes = [models.Index(fields=["assignable_type", "assignable_id"], name="assignment_target")]

    def __str__(self):
        return _("Исполнитель №%(assignee)s · мероприятие №%(event)s") % {
            "assignee": self.assignable_id, "event": self.event_id,
        }

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    @property
    def report_responsible(self):
        _, user_type = assignment_types()
        return self.assignable if self.assignable_type_id == user_type.pk else self.responsible_user

    def clean(self):
        department_type, user_type = assignment_types()
        if self.assignable_type_id not in {department_type.pk, user_type.pk}:
            raise ValidationError(_("Исполнителем может быть департамент или должностное лицо."))
        target = self.assignable
        if target is None:
            raise ValidationError(_("Исполнитель не найден."))
        if self.assignable_type_id == user_type.pk and target.role != Role.OFFICIAL:
            raise ValidationError(_("Назначить лично можно только должностное лицо."))
        if self.responsible_user_id and (
            self.assignable_type_id != department_type.pk
            or self.responsible_user.department_id != self.assignable_id
            or self.responsible_user.role != Role.STAFF
        ):
            raise ValidationError({
                "responsible_user": _("Выберите сотрудника назначенного департамента."),
            })

        if ((self.assignable_type_id == user_type.pk and not target.is_active)
                or (self.responsible_user_id and not self.responsible_user.is_active)):
            previous = type(self).objects.filter(pk=self.pk).values(
                "assignable_type_id", "assignable_id", "responsible_user_id",
            ).first() or {}
            if self.assignable_type_id == user_type.pk and not target.is_active and (
                previous.get("assignable_type_id"), previous.get("assignable_id"),
            ) != (self.assignable_type_id, self.assignable_id):
                raise ValidationError(_("Выберите действующее должностное лицо."))
            if (self.responsible_user_id and not self.responsible_user.is_active
                    and previous.get("responsible_user_id") != self.responsible_user_id):
                raise ValidationError({"responsible_user": _("Выберите действующего сотрудника.")})


class EventObserver(TimestampedModel):
    pk = models.CompositePrimaryKey("event_id", "user_id")
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="observers")
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="observed_events")
    added_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="added_observers")

    class Meta:
        db_table = "event_observers"
