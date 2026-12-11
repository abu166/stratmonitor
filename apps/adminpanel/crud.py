from dataclasses import dataclass

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views import View

from apps.accounts.models import Department, User
from apps.audit.services import AuditLogger, snapshot
from apps.core.authz import RoleRequiredMixin, authorize
from apps.core.enums import AuditAction
from apps.core.forms import DeleteForm
from apps.core.locking import for_update, lock_users
from apps.core.models import RevisionedModel
from apps.core.pagination import paginate
from apps.core.revisions import RevisionConflict, RevisionForm, check_revision, show_conflict

from apps.plan.models import Direction
from apps.reports.models import ReportingPeriod

from .services import check_deletable, clear_department_links, save_record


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
        instance = self.get_instance(request, pk)
        form = self.get_form(instance, request.POST)
        try:
            with transaction.atomic():
                instance = self.lock_instance(request, instance)
                before = snapshot(instance, self.resource.form.Meta.fields) if instance else {}
                form = self.get_form(instance, request.POST)
                if not form.is_valid():
                    return self.render_form(request, instance, form)
                if isinstance(instance, RevisionedModel):
                    check_revision(instance, form.cleaned_data["revision"])
                if self.action == "delete":
                    check_deletable(request, instance)
                    clear_department_links(instance)
                    AuditLogger.record(AuditAction.DELETE, instance, request=request, changes=before)
                    instance.delete()
                else:
                    save_record(request, form, before)
        except RevisionConflict as error:
            return show_conflict(request, form, error) or self.render_form(request, instance, form)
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

    def get_instance(self, request, pk):
        queryset = self.resource.model.objects.all()
        instance = get_object_or_404(queryset, pk=pk) if pk is not None else None
        authorize(request.user, self.resource.permission, instance)
        return instance

    def lock_instance(self, request, instance):
        model, deleting = self.resource.model, self.action == "delete"
        if model is User:
            users = lock_users(
                request.user, *([instance.pk] if instance else []), roles=self.roles,
                include_admins=instance is not None, delete=deleting,
            )
            if instance:
                user = users.get(instance.pk)
                if user is None:
                    raise Http404
                list(for_update(user.headed_departments.all()))
                return user
        if model is Department:
            try:
                head_id = int(request.POST.get("head_user", ""))
            except ValueError:
                head_id = 0
            head_ids = [head_id] if 0 < head_id <= 2**63 - 1 else []
            lock_users(
                request.user, *head_ids, roles=self.roles,
                department_id=instance.pk if instance and deleting else None,
            )
        if instance is not None and (model is not Direction or deleting):
            instance = get_object_or_404(for_update(model.objects.all(), delete=deleting), pk=instance.pk)
        if model is ReportingPeriod:
            lock_users(request.user, roles=self.roles)
        authorize(request.user, self.resource.permission, instance)
        return instance

    def get_form(self, instance, data=None):
        if self.action == "delete":
            return RevisionForm(data, revision=instance.revision) if isinstance(instance, RevisionedModel) else DeleteForm(data)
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
