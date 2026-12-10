from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_safe

from apps.contacts.models import ImportantContact
from apps.core.authz import role_required
from apps.core.enums import Role


@login_required
@require_safe
def home(request):
    return render(request, "layouts/home.html")


@login_required
@require_safe
def contacts(request):
    return render(request, "contacts/index.html", {"contacts": ImportantContact.objects.all()})


@login_required
@require_safe
def calendar(request):
    return render(request, "layouts/pending.html", {"heading": _("Календарь")})


@role_required(Role.DSK)
@require_safe
def review(request):
    return render(request, "layouts/pending.html", {"heading": _("Проверка")})


@role_required(Role.DSK, Role.LEADERSHIP)
@require_safe
def exports(request):
    return render(request, "layouts/pending.html", {"heading": _("Отчёты и выгрузка")})


@role_required(Role.DSK)
@require_safe
def imports(request):
    return render(request, "layouts/pending.html", {"heading": _("Импорт")})
