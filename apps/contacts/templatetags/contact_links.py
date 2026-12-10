from django import template

from apps.contacts.queries import active_head
from apps.contacts.search import phone_digits

register = template.Library()
register.filter("active_head", active_head)


@register.filter
def dial_number(value):
    digits = phone_digits(value)
    return f"+{digits}" if digits and value.lstrip().startswith("+") else digits
