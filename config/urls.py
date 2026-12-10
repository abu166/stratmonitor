from django.urls import include, path

from apps.core import views

urlpatterns = [
    path("", views.home, name="home"),
    path("accounts/", include("apps.accounts.urls")),
    path("events/", include("apps.plan.urls")),
    path("administration/", include("apps.adminpanel.urls")),
    path("calendar/", views.calendar, name="calendar"),
    path("contacts/", views.contacts, name="contacts"),
    path("review/", views.review, name="review"),
    path("exports/", views.exports, name="exports"),
    path("imports/", views.imports, name="imports"),
]
