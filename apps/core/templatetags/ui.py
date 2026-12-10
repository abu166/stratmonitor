from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django import template
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.enums import ExecutionStatus, ReportState
from apps.plan.navigation import card_url

register = template.Library()


@register.simple_tag(takes_context=True)
def open_event(context, event_id, period_id=None, fragment=""):
    return card_url(event_id, period_id, origin=context["request"].get_full_path(), fragment=fragment)


@register.filter
def keep_origin(url, origin):
    if not origin:
        return url
    return url + ("&" if "?" in url else "?") + urlencode({"from": origin})


@register.filter
def key(mapping, name):
    return mapping.get(name)


@register.filter
def ru_number(value):
    if value is None or value == "":
        return "—"
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return value
    if not number.is_finite():
        return value
    whole, _, fraction = format(number, ",f").partition(".")
    fraction = fraction.rstrip("0")
    whole = whole.replace(",", "\u202f")
    return f"{whole},{fraction}" if fraction else whole


@register.inclusion_tag("components/badge.html")
def status_badge(value):
    status = ExecutionStatus(value) if value else None
    return {
        "label": status.label if status else _("Не оценено"),
        "color": status.color if status else "bg-slate-100 text-slate-700",
    }


@register.inclusion_tag("components/badge.html")
def report_state_badge(value):
    state = ReportState(value) if value else None
    return {
        "label": state.label if state else _("Нужно заполнить"),
        "color": state.color if state else "bg-slate-100 text-slate-700",
    }


@register.inclusion_tag("components/direction_badge.html")
def direction_badge(direction):
    return {"direction": direction}


@register.inclusion_tag("components/badge.html")
def deadline_badge(deadline):
    if deadline is None:
        return {"label": _("Срок не задан"), "color": "bg-slate-100 text-slate-700"}
    days = (deadline - timezone.localdate()).days
    color = "bg-slate-100 text-slate-700"
    if days < 0:
        color = "bg-rose-100 text-rose-800"
    elif days <= 7:
        color = "bg-amber-100 text-amber-900"
    if days < 0:
        urgency = _("Просрочено")
    elif days == 0:
        urgency = _("Сегодня")
    else:
        urgency = _("через %(days)s дн.") % {"days": days}
    return {"label": "%s · %s" % (deadline.strftime("%d.%m.%Y"), urgency), "color": color}


@register.inclusion_tag("components/kpi_tile.html")
def kpi_tile(label, value):
    return {"label": label, "value": value}


@register.inclusion_tag("components/filter_bar.html")
def filter_bar(form):
    return {"form": form}


@register.inclusion_tag("components/empty_state.html")
def empty_state(label=None):
    return {"label": label or _("Записей пока нет.")}


@register.inclusion_tag("components/card.html")
def card(title, text=None, *, page_heading=False):
    return {"title": title, "text": text, "page_heading": page_heading}
