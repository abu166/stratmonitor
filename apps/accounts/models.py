from typing import ClassVar

from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from apps.core.enums import Role
from apps.core.models import RevisionedModel, TimestampedModel


class Department(TimestampedModel, RevisionedModel):
    name = models.CharField(_("Название"), max_length=255)
    short_name = models.CharField(_("Краткое название"), max_length=80)
    landline = models.CharField(_("Городской телефон"), max_length=40, null=True, blank=True)  # noqa: DJ001 - nullable per SPEC §3.
    room = models.CharField(_("Кабинет"), max_length=40, null=True, blank=True)  # noqa: DJ001 - nullable per SPEC §3.
    email = models.EmailField(_("Электронная почта"), null=True, blank=True)  # noqa: DJ001 - nullable per SPEC §3.
    head_user = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="headed_departments", verbose_name=_("Руководитель"),
    )
    is_active = models.BooleanField(_("Действующий"), default=True)

    class Meta:
        db_table = "departments"
        ordering = ("name", "pk")

    def __str__(self):
        return self.name


class UserManager(BaseUserManager):
    use_in_migrations = True

    @classmethod
    def normalize_email(cls, email):
        return super().normalize_email(email).strip().lower()

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError(_("Укажите электронную почту."))
        user = self.model(email=self.normalize_email(email), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if not (extra_fields["is_staff"] and extra_fields["is_superuser"]):
            raise ValueError(_("Для суперпользователя требуются оба флага Django."))
        return self.create_user(email, password, **extra_fields)


class User(AbstractUser, TimestampedModel, RevisionedModel):
    username = None
    email = models.EmailField(_("Электронная почта"), unique=True)
    patronymic = models.CharField(_("Отчество"), max_length=150, blank=True)
    role = models.CharField(_("Роль"), choices=Role, max_length=16, default=Role.STAFF)
    department = models.ForeignKey(
        Department, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="users", verbose_name=_("Департамент"),
    )
    position = models.CharField(_("Должность"), max_length=150, blank=True)
    phone_mobile = models.CharField(_("Мобильный телефон"), max_length=40, blank=True)
    show_mobile_in_contacts = models.BooleanField(_("Показывать мобильный телефон в справочнике"), default=False)
    phone_internal = models.CharField(_("Внутренний номер"), max_length=20, blank=True)
    is_active = models.BooleanField(_("Активен"), default=True)
    mail_optional = models.BooleanField(_("Получать необязательные письма"), null=True, blank=True, default=None)
    last_login_at = models.DateTimeField(null=True, blank=True)
    credential_version = models.PositiveBigIntegerField(default=0, editable=False)

    objects = UserManager()
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    class Meta:
        db_table = "users"
        ordering = ("last_name", "first_name", "pk")
        constraints = [
            models.UniqueConstraint(Lower("email"), name="users_email_ci_unique"),
            models.CheckConstraint(condition=models.Q(role__in=Role.values), name="user_valid_role"),
        ]

    def save(self, *args, **kwargs):
        self.email = UserManager.normalize_email(self.email)
        return super().save(*args, **kwargs)

    def get_full_name(self):
        return " ".join(filter(None, [self.last_name, self.first_name, self.patronymic])) or self.email

    def __str__(self):
        return self.get_full_name()
