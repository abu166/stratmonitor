from django.urls import path
from django.utils.translation import gettext_lazy as _

from apps.accounts.permissions import can_manage_department, can_manage_user
from apps.contacts.permissions import can_manage_important_contact
from apps.core.enums import Role
from apps.reports.permissions import can_manage_period

from . import settings_views, views
from .crud import Resource, resource_patterns
from .forms import DepartmentForm, ImportantContactForm, PeriodForm, UserForm

app_name = "adminpanel"
resources = (
    Resource("users", _("Пользователи"), _("Пользователь"), (Role.ADMIN,), can_manage_user, UserForm),
    Resource("departments", _("Департаменты"), _("Департамент"), (Role.ADMIN,), can_manage_department, DepartmentForm),
    Resource("periods", _("Отчётные периоды"), _("Отчётный период"), (Role.ADMIN, Role.DSK), can_manage_period, PeriodForm),
    Resource("contacts", _("Важные номера"), _("Важный номер"), (Role.ADMIN, Role.DSK), can_manage_important_contact, ImportantContactForm),
)
urlpatterns = [
    path("settings/", settings_views.edit, name="settings"),
    path("audit/", views.audit_view, name="audit"),
    path("users/<int:pk>/password-link/", views.password_link, name="password_link"),
    path("users/<int:pk>/end-sessions/", views.end_sessions, name="end_sessions"),
    path("users/<int:pk>/password-link/confirm/", views.confirm_user_action, {"password": True}, name="confirm_password_link"),
    path("users/<int:pk>/end-sessions/confirm/", views.confirm_user_action, {"password": False}, name="confirm_end_sessions"),
    path("periods/<int:pk>/close/confirm/", views.confirm_period_state, {"close": True}, name="confirm_close_period"),
    path("periods/<int:pk>/reopen/confirm/", views.confirm_period_state, {"close": False}, name="confirm_reopen_period"),
    path("periods/<int:pk>/close/", views.period_state, {"close": True}, name="close_period"),
    path("periods/<int:pk>/reopen/", views.period_state, {"close": False}, name="reopen_period"),
]
for resource in resources:
    urlpatterns += resource_patterns(resource)
