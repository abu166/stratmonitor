from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import INTERNAL_RESET_SESSION_TOKEN, LoginView, PasswordResetConfirmView
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_http_methods

from apps.audit.services import AuditLogger
from apps.core.authz import authorize
from apps.core.enums import AuditAction
from apps.core.locking import for_update
from apps.core.ratelimit import bucket_key, client_ip, consume, rate_limit, rate_limited_response, retry_after

from .credentials import credential_token_generator
from .forms import EmailLoginForm, MailPreferenceForm, PasswordSetupForm, SignOutForm
from .permissions import can_view_profile


class EmailLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = EmailLoginForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        ip = client_ip(request)
        email = request.POST.get("username", "").strip().lower()
        self.failure_limits = (
            (bucket_key("login-ip-failures", ip), settings.LOGIN_IP_FAILURE_LIMIT),
            (bucket_key("login-failures", (email, ip)), 5),
        )
        for key, limit in self.failure_limits:
            wait = retry_after(key, limit, 60)
            if wait is not None:
                return rate_limited_response(wait)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        with transaction.atomic():
            # Recheck under lock, starting with the IP to bound email bucket creation.
            for key, limit in self.failure_limits:
                wait = consume(key, 1, limit, 60)
                if wait is not None:
                    return rate_limited_response(wait)
        return super().form_invalid(form)

    @transaction.atomic
    def form_valid(self, form):
        response = super().form_valid(form)
        user = form.get_user()
        user.last_login_at = user.last_login or timezone.now()
        user.save(update_fields=["last_login_at"])
        AuditLogger.record(AuditAction.LOGIN, user, request=self.request, actor=user)
        return response


@method_decorator(rate_limit("set-password", 5, 60, identity=client_ip), name="dispatch")
class PasswordSetupView(PasswordResetConfirmView):
    template_name = "accounts/set_password.html"
    form_class = PasswordSetupForm
    success_url = reverse_lazy("accounts:password_done")
    token_generator = credential_token_generator

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        return user if user is not None and user.is_active else None

    def form_valid(self, form):
        response = super().form_valid(form)
        AuditLogger.record(AuditAction.PASSWORD_SET, self.user, request=self.request, actor=self.user)
        return response

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        # Re-check the token after serializing concurrent password submissions.
        from .models import User

        if self.user is not None:
            self.user = for_update(User.objects.filter(pk=self.user.pk)).first()
        session_token = request.session.get(INTERNAL_RESET_SESSION_TOKEN)
        if not self.user or not self.user.is_active or not self.token_generator.check_token(self.user, session_token):
            self.validlink = False
            return self.render_to_response(self.get_context_data())
        return super().post(request, *args, **kwargs)


@login_required
@require_POST
def sign_out(request):
    if SignOutForm(request.POST).is_valid():
        logout(request)
    return redirect("accounts:login")


@login_required
@require_http_methods(["GET", "POST"])
def profile(request):
    authorize(request.user, can_view_profile, request.user)
    form = MailPreferenceForm(request.POST if request.method == "POST" else None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        user = form.save(commit=False)
        user.save(update_fields=[*form.Meta.fields, "updated_at"])
        messages.success(request, _("Настройки профиля сохранены."))
        return redirect("accounts:profile")
    return render(request, "accounts/profile.html", {"form": form})
