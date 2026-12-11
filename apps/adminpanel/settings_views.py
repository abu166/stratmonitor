from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.core.authz import authorize, role_required
from apps.core.enums import Role
from apps.core.revisions import RevisionConflict, show_conflict
from apps.core.system_settings import current_settings

from .forms import SystemSettingsForm
from .permissions import can_manage_system_settings
from .services import save_system_settings


@role_required(Role.ADMIN)
@require_http_methods(["GET", "POST"])
def edit(request):
    authorize(request.user, can_manage_system_settings)
    values = current_settings(request=request)
    form = SystemSettingsForm(request.POST if request.method == "POST" else None, instance=values)
    form.fields["revision"].required = True
    if request.method == "POST" and form.is_valid():
        try:
            save_system_settings(request, form.cleaned_data)
        except RevisionConflict as error:
            response = show_conflict(request, form, error)
            if response is not None:
                return response
        else:
            messages.success(request, _("Системные настройки сохранены."))
            return redirect("adminpanel:settings")
    return render(request, "admin/settings.html", {"form": form})
