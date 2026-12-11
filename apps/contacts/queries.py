from re import fullmatch

from django.db.models import Case, CharField, Q, Value, When
from django.db.models.functions import Concat

from apps.accounts.models import Department, User
from apps.core.search import FoldedText

from .models import ImportantContact
from .search import PhoneDigits, phone_digits


def directory(tab, query):
    if tab == "departments":
        rows = Department.objects.select_related("head_user")
        fields = ["name", "short_name", "email", "head_user__first_name", "head_user__last_name",
                  "head_user__patronymic", "head_user__email"]
        phones = ["landline"]
    elif tab == "important":
        rows = ImportantContact.objects.all()
        fields, phones = ["title", "note"], ["phone"]
    else:
        rows = User.objects.filter(is_active=True).select_related("department").annotate(
            directory_mobile=Case(When(show_mobile_in_contacts=True, then="phone_mobile"),
                                  default=Value(""), output_field=CharField()),
        ).defer("phone_mobile")
        fields = ["last_name", "first_name", "patronymic", "position", "department__name",
                  "department__short_name", "email"]
        phones = ["directory_mobile", "phone_internal"]
    if not query:
        return rows
    text = []
    for field in [*fields, *phones]:
        if text:
            text.append(Value(" "))
        text.append(field)
    rows = rows.alias(search_text=FoldedText(Concat(*text, output_field=CharField())))
    tokens = [query] if fullmatch(r"[0-9+().\s-]+", query) else query.casefold().split()
    for token in tokens:
        matches = Q(search_text__contains=token.casefold())
        if fullmatch(r"[0-9+().\s-]+", token) and (digits := phone_digits(token)):
            for index, phone in enumerate(phones):
                alias = f"search_phone_{index}"
                rows = rows.alias(**{alias: PhoneDigits(phone)})
                matches |= Q(**{f"{alias}__contains": digits})
        rows = rows.filter(matches)
    return rows
