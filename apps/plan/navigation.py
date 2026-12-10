from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme


def card_origin(request):
    target = request.GET.get("from", "")
    if url_has_allowed_host_and_scheme(target, allowed_hosts=set()) and target.partition("?")[0] in {
        reverse("plan:index"), reverse("review"),
    }:
        return target
    return ""


def card_url(event_id, period_id=None, *, tab=None, origin="", fragment="", **extra):
    query = {key: value for key, value in {
        "tab": tab, "period": period_id, "from": origin, **extra,
    }.items() if value}
    return reverse("plan:detail", args=[event_id], query=query or None, fragment=fragment or None)
