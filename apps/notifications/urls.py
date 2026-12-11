from django.urls import path

from . import views

app_name = "notifications"
urlpatterns = [
    path("<int:pk>/digest/", views.digest, name="digest"),
    path("<int:pk>/read/", views.mark_read, name="read"),
    path("read-all/", views.mark_all_read, name="read_all"),
]
