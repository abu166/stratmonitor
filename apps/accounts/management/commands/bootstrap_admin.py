from time import sleep

from django import forms
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, OperationalError, connection, transaction
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.accounts.services import password_setup_url, queue_password_link
from apps.audit.services import AuditLogger
from apps.core.enums import AuditAction, Role


class Command(BaseCommand):
    help = "Создаёт первого активного администратора и выдаёт ссылку установки пароля."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--name", default="")
        parser.add_argument("--send-email", action="store_true", help=_("Отправить ссылку через очередь почты."))

    def handle(self, *args, **options):
        form = BootstrapForm({"email": options["email"], "name": options["name"]})
        if not form.is_valid():
            raise CommandError(" ".join(message for errors in form.errors.values() for message in errors))
        if not settings.PUBLIC_BASE_URL:
            raise CommandError(_("Для выдачи ссылки настройте PUBLIC_BASE_URL."))
        email = User.objects.normalize_email(form.cleaned_data["email"])
        try:
            user = provision_admin(email, form.cleaned_data["name"], options["send_email"])
        except IntegrityError:
            if User.objects.filter(email__iexact=email).exists():
                raise CommandError(_("Учётная запись с такой почтой уже существует.")) from None
            raise
        if options["send_email"]:
            self.stdout.write(_("Ссылка установки пароля поставлена в очередь."))
        else:
            self.stdout.write(password_setup_url(user))


class BootstrapForm(forms.Form):
    email = forms.EmailField(max_length=254)
    name = forms.CharField(max_length=150, required=False)


def provision_admin(email, name, send_email):
    for attempt in range(6):
        try:
            return bootstrap(email, name, send_email)
        except OperationalError as error:
            if connection.vendor != "sqlite" or "locked" not in str(error).lower() or attempt == 5:
                raise
            sleep(0.02 * 2**attempt)


@transaction.atomic
def bootstrap(email, name, send_email):
    # The user content type already exists after migrate, even when the users table is empty.
    ContentType.objects.select_for_update().get(app_label="accounts", model="user")
    if User.objects.filter(role=Role.ADMIN, is_active=True).exists():
        raise CommandError(_("Активный администратор уже существует."))
    if User.objects.filter(email__iexact=email).exists():
        raise CommandError(_("Учётная запись с такой почтой уже существует."))
    user = User.objects.create_user(email, first_name=name, role=Role.ADMIN, is_active=True)
    AuditLogger.record(AuditAction.CREATE, user, changes={"role": Role.ADMIN, "source": "bootstrap_admin"})
    if send_email:
        queue_password_link(user, origin="bootstrap_admin")
    AuditLogger.record(AuditAction.PASSWORD_LINK, user, changes={"delivery": "email" if send_email else "terminal"})
    return user
