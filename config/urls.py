from django.urls import include, path

from apps.calendar_app import views as calendar_views
from apps.contacts import views as contacts_views
from apps.core import views
from apps.reports import views as reports_views

urlpatterns = [
    path("", views.home, name="home"),
    path("accounts/", include("apps.accounts.urls")),
    path("events/", include("apps.plan.urls")),
    path("administration/", include("apps.adminpanel.urls")),
    path("calendar/", calendar_views.index, name="calendar"),
    path("calendar/personal/", include("apps.calendar_app.urls")),
    path("notifications/", include("apps.notifications.urls")),
    path("contacts/", contacts_views.index, name="contacts"),
    path("review/", reports_views.review, name="review"),
    path("exports/", views.exports, name="exports"),
    path("imports/", views.imports, name="imports"),
]
