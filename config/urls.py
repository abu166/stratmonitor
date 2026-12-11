from django.urls import include, path

from apps.analytics.views import dashboard
from apps.calendar_app import views as calendar_views
from apps.contacts import views as contacts_views
from apps.core.health import healthz, readyz
from apps.core.uploads import edge_too_large
from apps.exports import views as export_views
from apps.imports import views as import_views
from apps.reports import views as reports_views

urlpatterns = [
    path("healthz", healthz, name="healthz"),
    path("readyz", readyz, name="readyz"),
    path("_upload-too-large", edge_too_large, name="upload_too_large"),
    path("", dashboard, name="home"),
    path("accounts/", include("apps.accounts.urls")),
    path("events/", include("apps.plan.urls")),
    path("administration/", include("apps.adminpanel.urls")),
    path("calendar/", calendar_views.index, name="calendar"),
    path("calendar/agenda/<str:day>/", calendar_views.agenda, name="calendar_agenda"),
    path("calendar/personal/", include("apps.calendar_app.urls")),
    path("notifications/", include("apps.notifications.urls")),
    path("contacts/", contacts_views.index, name="contacts"),
    path("review/", reports_views.review, name="review"),
    path("exports/", export_views.index, name="exports"),
    path("exports/<int:pk>/regenerate/", export_views.regenerate, name="export_regenerate"),
    path("exports/<int:pk>/download/", export_views.download, name="export_download"),
    path("imports/", import_views.index, name="imports"),
    path("imports/<int:pk>/mapping/", import_views.mapping, name="import_mapping"),
    path("imports/<int:pk>/generate-preview/", import_views.generate_preview, name="import_generate_preview"),
    path("imports/<int:pk>/wait/", import_views.waiting, name="import_wait"),
    path("imports/<int:pk>/work-status/", import_views.work_status, name="import_work_status"),
    path("imports/<int:pk>/preview/", import_views.preview, name="import_preview"),
]
