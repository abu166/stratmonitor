from re import fullmatch, sub

from apps.accounts.models import Department, User

from .models import ImportantContact


def directory(tab, query):
    if tab == "departments":
        rows = Department.objects.filter(is_active=True).select_related("head_user")
        fields = _department_fields
    elif tab == "important":
        rows = ImportantContact.objects.all()
        fields = _important_fields
    else:
        rows = User.objects.filter(is_active=True).select_related("department")
        fields = _staff_fields
    if not query:
        return rows
    tokens = query.casefold().split()
    return [row for row in rows.iterator() if _matches(*fields(row), tokens)]


def _department_fields(row):
    return (row.name, row.short_name, row.email, active_head(row)), (row.landline,)


def _important_fields(row):
    return (row.title, row.note), (row.phone,)


def _staff_fields(row):
    return (
        row.get_full_name(), row.position, row.department, row.department.short_name if row.department else "", row.email,
    ), (row.phone_mobile, row.phone_internal)


def _matches(fields, phones, tokens):
    searchable = " ".join(str(value).casefold() for value in (*fields, *phones) if value)
    numbers = [phone_digits(phone) for phone in phones]
    for token in tokens:
        if token in searchable:
            continue
        digits = phone_digits(token)
        if not digits or not fullmatch(r"[0-9+().-]+", token) or not any(digits in number for number in numbers):
            return False
    return True


def phone_digits(value):
    return sub(r"[^0-9]", "", value or "")


def active_head(department):
    head = department.head_user
    return head.get_full_name() if head and head.is_active else ""
