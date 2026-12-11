from hashlib import sha256
from json import dumps
from re import fullmatch

from django.utils.translation import gettext_lazy as _

from .models import ImportMapping

FIELDS = {
    "code": (_("Код"), ("код мероприятия",)),
    "title": (_("Название"), ("мероприятие", "наименование", "название мероприятия", "наименование мероприятия")),
    "direction": (_("Номер направления"), ("направление", "№ направления")),
    "executors": (_("Исполнители"), ("исполнитель", "департамент", "департаменты", "ответственные", "ответственный")),
    "target": (_("Целевое значение"), ("цель", "план", "ожидаемый результат")),
    "unit": (_("Единица измерения"), ("единица", "ед. изм.")),
    "deadline": (_("Срок"), ("срок исполнения", "дедлайн", "дата")),
    "actual": (_("Фактическое значение"), ("факт", "фактический показатель")),
    "status": (_("Статус"), ("статус исполнения", "исполнение", "отметка об исполнении")),
    "comment": (_("Комментарий"), ("комментарий исполнителя", "примечание")),
}


def normalized(value):
    return " ".join(value.casefold().split())


SERIAL_HEADERS = {"№", "№ п/п"}


def header_names(header):
    return [normalized(part) for part in reversed(header.split(" / "))]


def serial_column(header):
    return bool(SERIAL_HEADERS.intersection(header_names(header)))


def looks_like_code(value):
    return bool(fullmatch(r"[0-9]+(?:\.[0-9]+)+", value))


class ImportMapper:
    def __init__(self, headers):
        self.headers = headers
        self.signature = sha256(dumps([normalized(header) for header in headers]).encode()).hexdigest()

    def initial(self, user, rows=()):
        saved = ImportMapping.objects.filter(user=user, signature=self.signature).first()
        if saved and ("code" not in saved.mapping or not serial_column(self.headers[saved.mapping["code"]])):
            return saved.mapping
        names = [header_names(name) for name in self.headers]
        mapping = {}
        for key, (label, aliases) in FIELDS.items():
            possible = {normalized(str(label)), *aliases}
            index = next((i for i, name in enumerate(names) if possible.intersection(name)), None)
            if index is not None:
                mapping[key] = index
        if "code" not in mapping:
            for i, header in enumerate(self.headers):
                if serial_column(header):
                    values = [row[i] for _, row in rows if i < len(row) and row[i]]
                    if values and all(looks_like_code(getattr(value, "value", value)) for value in values):
                        mapping["code"] = i
                        break
        return mapping

    def remember(self, user, mapping):
        ImportMapping.objects.update_or_create(user=user, signature=self.signature, defaults={"mapping": mapping})
