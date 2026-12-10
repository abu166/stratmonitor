from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_safe

from apps.core.authz import role_required
from apps.core.enums import Role


@login_required
@require_safe
def home(request):
    return render(request, "layouts/home.html")


@role_required(Role.DSK, Role.LEADERSHIP)
@require_safe
def exports(request):
    return render(request, "layouts/pending.html", {"heading": _("Отчёты и выгрузка")})


@role_required(Role.DSK)
@require_safe
def imports(request):
    return render(request, "layouts/pending.html", {"heading": _("Импорт")})
