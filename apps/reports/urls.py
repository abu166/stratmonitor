from django.urls import path

from . import views

app_name = "reports"
urlpatterns = [
    path("<int:period_id>/draft/", views.update, name="draft"),
    path("<int:period_id>/submit/", views.update, {"submit": True}, name="submit"),
    path("<int:period_id>/status/", views.assess, {"action": "status"}, name="status"),
    path("<int:period_id>/return/", views.assess, {"action": "return"}, name="return"),
    path("<int:period_id>/reopen/", views.assess, {"action": "reopen"}, name="reopen"),
    path("<int:period_id>/deadline/", views.assess, {"action": "deadline"}, name="deadline"),
    path("attachments/<int:attachment_id>/", views.download, name="download"),
    path("attachments/<int:attachment_id>/delete/", views.delete_attachment, name="delete_attachment"),
]
