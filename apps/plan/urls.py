from django.urls import include, path
from django.utils.translation import gettext_lazy as _

from apps.adminpanel.crud import Resource, resource_patterns
from apps.core.enums import Role

from . import edit_views, views
from .forms import DirectionForm, PlanForm
from .permissions import can_manage_direction, can_manage_plan

app_name = "plan"
urlpatterns = [
    path("", views.index, name="index"),
    path("tasks/", views.tasks, name="tasks"),
    path("new/", edit_views.create, name="create"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/reports/", include("apps.reports.urls")),
    path("<int:pk>/chat/", include("apps.chat.urls")),
    path("<int:pk>/edit/", edit_views.edit, name="edit"),
    path("<int:pk>/delete/", edit_views.delete, name="delete"),
    path("<int:pk>/assignments/<int:assignment_id>/responsible/", edit_views.responsible, name="responsible"),
]
urlpatterns += resource_patterns(Resource(
    "plans", _("Стратегические планы"), _("Стратегический план"), (Role.DSK,), can_manage_plan, PlanForm, namespace=app_name,
))
urlpatterns += resource_patterns(Resource(
    "directions", _("Направления"), _("Направление"), (Role.DSK,), can_manage_direction, DirectionForm, namespace=app_name,
))
