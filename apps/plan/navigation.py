from datetime import date

from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _


def origin_labels():
    return {
        reverse("plan:index"): _("Мероприятия"), reverse("review"): _("Проверка"),
        reverse("plan:tasks"): _("Мои задачи"), reverse("home"): _("Главная"),
        reverse("calendar"): _("Календарь"),
    }


def card_origin(request, *, query=None):
    if query is None:
        query = request.POST if request.method == "POST" and "from" in request.POST else request.GET
    target = query.get("from", "")
    if origin_label(target) and url_has_allowed_host_and_scheme(target, allowed_hosts=set()):
        return target
    return ""


def origin_label(target):
    path = target.partition("?")[0]
    if label := origin_labels().get(path):
        return label
    day = path.rstrip("/").rsplit("/", 1)[-1]
    if len(day) == 10:
        try:
            if path == reverse("calendar_agenda", args=[date.fromisoformat(day).isoformat()]):
                return _("Календарь")
        except ValueError:
            pass
    return None


def card_url(event_id, period_id=None, *, tab=None, origin="", fragment="", **extra):
    query = {key: value for key, value in {
        "tab": tab, "period": period_id, "from": origin, **extra,
    }.items() if value}
    return reverse("plan:detail", args=[event_id], query=query or None, fragment=fragment or None)


def report_post_back_url(request, match, *, query=None):
    if match and match.view_name in {"plan:reports:draft", "plan:reports:submit"}:
        return card_url(match.kwargs["pk"], match.kwargs["period_id"], origin=card_origin(request, query=query))
    return None
