from dataclasses import dataclass

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views import View

from apps.accounts.models import User
from apps.audit.services import AuditLogger, snapshot
from apps.core.authz import RoleRequiredMixin, authorize
from apps.core.enums import AuditAction
from apps.core.forms import DeleteForm
from apps.core.pagination import paginate

from .services import check_deletable, lock_active_admins, save_record


@dataclass(frozen=True)
class Resource:
    slug: str
    title: str
    singular: str
    roles: tuple
    permission: object
    form: type
    namespace: str = "adminpanel"

    @property
    def model(self):
        return self.form.Meta.model

    @property
    def list_url(self):
        return f"{self.namespace}:{self.slug}"

    @property
    def create_url(self):
        return f"{self.list_url}_create"

    @property
    def edit_url(self):
        return f"{self.list_url}_edit"

    @property
    def delete_url(self):
        return f"{self.list_url}_delete"


class ResourceView(RoleRequiredMixin, View):
    resource = None
    action = "list"
    http_method_names = ["get", "post", "head", "options"]

    @property
    def roles(self):
        return self.resource.roles

    def get(self, request, pk=None):
        if self.action == "list":
            authorize(request.user, self.resource.permission)
            items = self.resource.model.objects.all()
            return render(request, "admin/resource_list.html", {
                "resource": self.resource, "page": paginate(request, items),
            })
        instance = self.get_instance(request, pk)
        return self.render_form(request, instance, self.get_form(instance))

    def post(self, request, pk=None):
        if self.action == "list":
            return self.http_method_not_allowed(request)
        instance = None
        try:
            with transaction.atomic():
                if self.resource.model is User and pk is not None:
                    lock_active_admins()
                instance = self.get_instance(request, pk, lock=True)
                before = snapshot(instance, self.resource.form.Meta.fields) if instance else {}
                form = self.get_form(instance, request.POST)
                if not form.is_valid():
                    return self.render_form(request, instance, form)
                if self.action == "delete":
                    check_deletable(request, instance)
                    AuditLogger.record(AuditAction.DELETE, instance, request=request, changes=before)
                    instance.delete()
                else:
                    save_record(request, form, before)
        except (IntegrityError, ValidationError) as error:
            if isinstance(error, ValidationError):
                form.add_error(None, error)
            elif isinstance(error, ProtectedError) and isinstance(instance, User):
                form.add_error(None, _("У учётной записи есть связанные данные. Деактивируйте её."))
            else:
                form.add_error(None, _("Запись связана с другими данными или уже существует."))
            return self.render_form(request, instance, form)
        messages.success(request, _("Запись удалена.") if self.action == "delete" else _("Изменения сохранены."))
        return redirect(self.resource.list_url)

    def get_instance(self, request, pk, *, lock=False):
        queryset = self.resource.model.objects.all()
        if lock:
            queryset = queryset.select_for_update()
        instance = get_object_or_404(queryset, pk=pk) if pk is not None else None
        authorize(request.user, self.resource.permission, instance)
        return instance

    def get_form(self, instance, data=None):
        if self.action == "delete":
            return DeleteForm(data)
        return self.resource.form(data, instance=instance)

    def render_form(self, request, instance, form):
        return render(request, "admin/resource_form.html", {
            "resource": self.resource, "object": instance, "form": form, "deleting": self.action == "delete",
        })


def resource_patterns(resource):
    from django.urls import path

    actions = (("list", ""), ("create", "create/"), ("edit", "<int:pk>/edit/"), ("delete", "<int:pk>/delete/"))
    return [
        path(
            f"{resource.slug}/{suffix}", ResourceView.as_view(resource=resource, action=action),
            name=resource.slug if action == "list" else f"{resource.slug}_{action}",
        )
        for action, suffix in actions
    ]
