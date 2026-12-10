import re

from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, router, transaction
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.core.enums import Role, TargetType
from apps.core.models import TimestampedModel

from .visibility import EventQuerySet, assignment_types

HEX_COLOR = re.compile(r"\A#[0-9a-fA-F]{6}\Z")
YEAR_VALIDATORS = [MinValueValidator(1), MaxValueValidator(9999)]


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

    def clean(self):
        if self.year_from and self.year_to and self.year_from > self.year_to:
            raise ValidationError({"year_to": _("Конечный год должен быть не раньше начального.")})

    def __str__(self):
        return self.title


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

    @property
    def badge_color(self):
        return self.color if HEX_COLOR.fullmatch(self.color) else "#2E75B6"

    def validate_plan_change(self, using=None):
        if self.pk and self.event_set.using(using).exclude(strategic_plan_id=self.strategic_plan_id).exists():
            raise ValidationError({"strategic_plan": _("Направление с мероприятиями нельзя перенести в другой план.")})

    def clean(self):
        self.validate_plan_change()

    def save(self, *args, **kwargs):
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            if self.pk:
                type(self).objects.using(using).select_for_update().filter(pk=self.pk).first()
                self.validate_plan_change(using)
            return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.number}. {self.title}"


class Event(TimestampedModel):
    direction = models.ForeignKey(Direction, on_delete=models.PROTECT, verbose_name=_("Направление"))
    strategic_plan = models.ForeignKey(StrategicPlan, on_delete=models.PROTECT, editable=False)
    code = models.CharField(_("Код"), max_length=50)
    title = models.CharField(_("Название"), max_length=255)
    description = models.TextField(_("Описание"), blank=True)
    target_type = models.CharField(_("Тип цели"), max_length=8, choices=TargetType)
    target_value = models.DecimalField(_("Целевое значение"), max_digits=18, decimal_places=2, null=True, blank=True)
    unit = models.CharField(_("Единица измерения"), max_length=40, null=True, blank=True)
    target_year = models.PositiveSmallIntegerField(_("Целевой год"), validators=YEAR_VALIDATORS)
    deadline = models.DateField(_("Срок мероприятия"))
    created_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, editable=False)
    deleted_at = models.DateTimeField(null=True, blank=True, editable=False)
    objects = EventQuerySet.as_manager()

    class Meta:
        db_table = "events"
        ordering = ("code", "pk")
        constraints = [
            models.UniqueConstraint(fields=["strategic_plan", "code"], name="event_plan_code_unique"),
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

    def derive_plan(self, using=None, *, lock=False):
        directions = Direction.objects.using(using)
        if lock:
            directions = directions.select_for_update()
        self.strategic_plan_id = directions.values_list("strategic_plan_id", flat=True).get(pk=self.direction_id)

    def save(self, *args, **kwargs):
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            update_fields = kwargs.get("update_fields")
            if update_fields is not None and not {"direction", "direction_id"}.intersection(update_fields):
                if {"strategic_plan", "strategic_plan_id"}.intersection(update_fields):
                    raise ValueError("Change the event direction to change its plan.")
            else:
                self.derive_plan(using, lock=True)
                if update_fields is not None:
                    kwargs["update_fields"] = {*update_fields, "strategic_plan"}
            return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} · {self.title}"


class EventAssignee(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="assignees")
    assignable_type = models.ForeignKey("contenttypes.ContentType", on_delete=models.PROTECT)
    assignable_id = models.PositiveBigIntegerField()
    assignable = GenericForeignKey("assignable_type", "assignable_id")
    is_lead = models.BooleanField(_("Ведущий исполнитель"), default=False)
    responsible_user = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True,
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

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class EventObserver(TimestampedModel):
    pk = models.CompositePrimaryKey("event_id", "user_id")
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="observers")
    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="observed_events")
    added_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="added_observers")

    class Meta:
        db_table = "event_observers"
