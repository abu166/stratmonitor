from django import template

from apps.contacts.search import phone_digits

register = template.Library()


@register.filter
def dial_number(value):
    digits = phone_digits(value)
    return f"+{digits}" if digits and value.lstrip().startswith("+") else digits
