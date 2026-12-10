from django.urls import path

from . import views

app_name = "chat"
urlpatterns = [
    path("updates/", views.updates, name="updates"),
    path("post/", views.post, name="post"),
]
