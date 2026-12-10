from datetime import date
from decimal import Decimal

from django.utils.translation import gettext as _

from apps.accounts.models import Department, User
from apps.core.enums import Half, Role, TargetType
from apps.plan.models import Direction, Event, EventAssignee, EventObserver, StrategicPlan
from apps.plan.visibility import assignment_types
from apps.reports.models import ReportingPeriod

PASSWORD = "Password123"

DEPARTMENTS = (
    ("science", "Департамент науки и инноваций", "Наука", "Алексей", "Соколов", "Ольга", "Смирнова"),
    ("academic", "Департамент академической деятельности", "Академический", "Алия", "Омарова", "Лаура", "Исаева"),
    ("international", "Департамент международного сотрудничества", "Международный", "Айжан", "Нурланова", "Арман", "Ибраев"),
    ("digital", "Департамент цифровизации", "Цифровизация", "Данияр", "Сериков", "Илья", "Волков"),
    ("hr", "Департамент по работе с персоналом", "Персонал", "Мадина", "Ахметова", "Анна", "Ковалёва"),
    ("quality", "Департамент стратегии и качества корпоративного управления", "ДСК", "Айнур", "Абдрахманова", "Марат", "Ильясов"),
    ("student", "Департамент по работе со студентами", "Студенты", "Ирина", "Семенова", "Раушан", "Касымова"),
    ("finance", "Финансовый департамент", "Финансы", "Тимур", "Жумабаев", "Дарья", "Кузнецова"),
    ("library", "Научная библиотека", "Библиотека", "Камиля", "Садыкова", "Юлия", "Лебедева"),
    ("facilities", "Административно-хозяйственный департамент", "АХД", "Олег", "Тихонов", "Руслан", "Аскаров"),
    ("career", "Центр карьеры и трудоустройства", "Карьера", "Виктория", "Орлова", "Камилла", "Муратова"),
    ("legal", "Юридический департамент", "Юристы", "Елена", "Миронова", "Ерлан", "Даулетов"),
)

DIRECTIONS = (
    ("Качество образования", "#2E75B6", "academic", (
        "Обновить образовательные программы", "Провести внешнюю оценку программ",
        "Внедрить практико-ориентированные модули", "Расширить базу учебных практик",
        "Провести опрос выпускников о качестве обучения", "Разработать курсы по академической добросовестности",
        "Обновить методические материалы для магистратуры", "Организовать школу наставничества",
    )),
    ("Научная деятельность и инновации", "#28785D", "science", (
        "Привлечь грантовое финансирование исследований", "Оснастить лабораторию прикладных исследований",
        "Подать заявки на патенты", "Организовать конкурс студенческих исследований",
        "Увеличить число публикаций в рецензируемых журналах", "Создать каталог научного оборудования",
        "Поддержать проекты коммерциализации", "Выпустить сборник молодых исследователей",
    )),
    ("Интернационализация", "#6A5599", "international", (
        "Заключить соглашения об академической мобильности", "Организовать международную летнюю школу",
        "Увеличить число учебных курсов на английском языке", "Запустить программу двойного диплома",
        "Принять приглашённых преподавателей", "Провести неделю межкультурного обмена",
        "Поддержать участие студентов в международных конкурсах", "Подготовить каталог дисциплин для обмена",
    )),
    ("Цифровая трансформация", "#167788", "digital", (
        "Обновить платформу электронного обучения", "Оцифровать внутренние служебные документы",
        "Подключить подразделения к единой системе учёта", "Модернизировать сеть учебных корпусов",
        "Разработать личный кабинет преподавателя", "Перевести библиотечные заявки в электронный формат",
        "Провести обучение цифровым сервисам", "Разработать отчётность по цифровым сервисам",
    )),
    ("Кадровый потенциал и устойчивое развитие", "#A05728", "hr", (
        "Организовать повышение квалификации преподавателей", "Внедрить наставничество для новых сотрудников",
        "Провести оценку кадрового резерва", "Создать программу профессионального развития",
        "Обновить программу доступной среды", "Снизить потребление электроэнергии в корпусах",
        "Разработать систему раздельного сбора отходов", "Провести ярмарку вакансий для выпускников",
    )),
)


def seed_departments(reset):
    departments = {}
    for index, (slug, name, short, *names) in enumerate(DEPARTMENTS, 1):
        defaults = {
            "short_name": short, "landline": f"+7 (7172) 55-10-{index:02d}",
            "room": f"{200 + index}", "email": f"{slug}@stratmonitor.test", "is_active": True,
        }
        write = Department.objects.update_or_create if reset else Department.objects.get_or_create
        department, _created = write(name=name, defaults=defaults)
        departments[slug] = department, names
    return departments


def seed_users(departments, reset):
    accounts = {}

    def add(alias, role, first, last, position, department=None):
        email = f"{alias}@stratmonitor.test"
        defaults = {
            "role": role, "first_name": first, "last_name": last,
            "position": position, "department": department, "is_active": True,
            "phone_mobile": f"+7 (700) 555-01-{len(accounts) + 1:02d}",
            "phone_internal": str(300 + len(accounts)),
            "is_staff": False, "is_superuser": False,
        }
        write = User.objects.update_or_create if reset else User.objects.get_or_create
        user, created = write(email=email, defaults=defaults)
        if reset or created:
            user.set_password(PASSWORD)
            user.save(update_fields=["password"])
        accounts[alias] = user
        return user

    add("dsk", Role.DSK, "Гульнара", "Бекенова", _("Начальник управления стратегии"), departments["quality"][0])
    add("admin", Role.ADMIN, "Сергей", "Ким", _("Системный администратор"), departments["digital"][0])
    add("rector", Role.OFFICIAL, "Аскар", "Тулегенов", _("Ректор"))
    add("vice-rector", Role.OFFICIAL, "Сауле", "Досова", _("Проректор по науке"))
    add("leader", Role.LEADERSHIP, "Наталья", "Громова", _("Председатель наблюдательного совета"))
    for slug, (department, names) in departments.items():
        head = add(f"head.{slug}", Role.DEPT_HEAD, *names[:2], _("Руководитель подразделения"), department)
        add(f"staff.{slug}", Role.STAFF, *names[2:], _("Ведущий специалист"), department)
        if reset or department.head_user_id is None:
            department.head_user = head
            department.save(update_fields=["head_user", "updated_at"])
    return accounts


def seed_plan(departments, accounts, reset):
    plan_defaults = {
        "title": "Стратегический план развития университета на 2025–2029 годы",
        "year_from": 2025, "year_to": 2029, "approved_at": date(2025, 1, 24), "is_active": True,
    }
    plans = StrategicPlan.objects.update_or_create if reset else StrategicPlan.objects.get_or_create
    plan, _created = plans(approval_ref="ДЕМО-01/2025", defaults=plan_defaults)
    department_type, user_type = assignment_types()
    seeded_events = []
    for number, (title, color, department_slug, titles) in enumerate(DIRECTIONS, 1):
        directions = Direction.objects.update_or_create if reset else Direction.objects.get_or_create
        direction, _created = directions(strategic_plan=plan, number=number, defaults={"title": title, "color": color})
        for index, event_title in enumerate(titles, 1):
            target_type, value, unit = (
                (TargetType.AMOUNT, Decimal(1_250_000 * number), "тг"),
                (TargetType.PERCENT, Decimal(60 + number * 5), "%"),
                (TargetType.BINARY, None, None),
                (TargetType.PERCENT, Decimal(10 * index), "чел."),
            )[(index - 1) % 4]
            year = 2026 + (index - 1) // 4
            events = Event.objects.update_or_create if reset else Event.objects.get_or_create
            event, created = events(strategic_plan=plan, code=f"{number}.{index}.1", defaults={
                "direction": direction, "title": event_title, "target_type": target_type,
                "target_value": value, "unit": unit, "target_year": year,
                "deadline": date(year, (3, 6, 9, 12)[(index - 1) % 4], 20),
                "created_by": accounts["dsk"], "deleted_at": None,
            })
            seeded_events.append(event)
            if not reset and not created:
                continue
            if reset:
                event.assignees.all().delete()
                event.observers.all().delete()
            EventAssignee.objects.create(
                event=event, assignable_type=department_type, assignable_id=departments[department_slug][0].pk,
                is_lead=index % 3 != 0, responsible_user=accounts[f"staff.{department_slug}"],
            )
            if index % 2 == 0 or index % 3 == 0:
                official = accounts["rector" if index % 2 == 0 else "vice-rector"]
                EventAssignee.objects.create(
                    event=event, assignable_type=user_type, assignable_id=official.pk, is_lead=index % 3 == 0,
                )
            if index % 2 == 0:
                EventObserver.objects.create(event=event, user=accounts["leader"], added_by=accounts["dsk"])

    return seeded_events


def seed_periods(reset):
    periods = ReportingPeriod.objects.update_or_create if reset else ReportingPeriod.objects.get_or_create
    for year in (2026, 2027):
        for half in Half:
            month, day = (9, 30) if half == Half.FIRST else (12, 31)
            periods(year=year, half=half, defaults={
                "submission_opens_on": date(year, month, 1), "submission_deadline": date(year, month, day),
                "closed_at": None,
            })
