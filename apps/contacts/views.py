from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_safe

from apps.core.forms import SearchForm
from apps.core.pagination import paginate

from .queries import directory


@login_required
@require_safe
def index(request):
    tabs = {"staff": _("Сотрудники"), "departments": _("Департаменты"), "important": _("Важные номера")}
    tab = request.GET.get("tab", "important")
    if tab not in tabs:
        tab = "important"
    form = SearchForm(request.GET)
    form.is_valid()
    page = paginate(request, directory(tab, form.cleaned_data.get("q", "")))
    return render(request, "contacts/index.html", {"form": form, "tabs": tabs, "tab": tab, "page": page})
