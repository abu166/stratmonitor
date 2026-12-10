from django.urls import path
from django.views.generic import TemplateView

from . import views

app_name = "accounts"
urlpatterns = [
    path("login/", views.EmailLoginView.as_view(), name="login"),
    path("logout/", views.sign_out, name="logout"),
    path("profile/", views.profile, name="profile"),
    path("set-password/<uidb64>/<token>/", views.PasswordSetupView.as_view(), name="set_password"),
    path("password-ready/", TemplateView.as_view(template_name="accounts/password_done.html"), name="password_done"),
]
