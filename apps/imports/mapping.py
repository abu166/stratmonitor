from hashlib import sha256
from json import dumps

from django.utils.translation import gettext_lazy as _

from .models import ImportMapping

FIELDS = {
    "code": (_("Код"), ("код мероприятия", "№")),
    "title": (_("Название"), ("мероприятие", "наименование", "название мероприятия")),
    "direction": (_("Номер направления"), ("направление", "№ направления")),
    "executors": (_("Исполнители"), ("исполнитель", "департамент", "департаменты", "ответственные")),
    "target": (_("Целевое значение"), ("цель", "план")),
    "unit": (_("Единица измерения"), ("единица", "ед. изм.")),
    "deadline": (_("Срок"), ("срок исполнения", "дедлайн", "дата")),
    "actual": (_("Фактическое значение"), ("факт", "фактический показатель")),
    "status": (_("Статус"), ("статус исполнения", "исполнение")),
    "comment": (_("Комментарий"), ("комментарий исполнителя", "примечание")),
}


def normalized(value):
    return " ".join(value.casefold().split())


class ImportMapper:
    def __init__(self, headers):
        self.headers = headers
        self.signature = sha256(dumps([normalized(header) for header in headers]).encode()).hexdigest()

    def initial(self, user):
        saved = ImportMapping.objects.filter(user=user, signature=self.signature).first()
        if saved:
            return saved.mapping
        names = [normalized(name) for name in self.headers]
        mapping = {}
        for key, (label, aliases) in FIELDS.items():
            possible = {normalized(str(label)), *aliases}
            index = next((i for i, name in enumerate(names) if name in possible), None)
            if index is not None:
                mapping[key] = index
        return mapping

    def remember(self, user, mapping):
        ImportMapping.objects.update_or_create(user=user, signature=self.signature, defaults={"mapping": mapping})
