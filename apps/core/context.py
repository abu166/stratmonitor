from django.utils.translation import gettext_lazy as _

from apps.core.enums import Role
from apps.core.system_settings import current_settings
from apps.notifications.permissions import latest_notifications, visible_notifications


def branding(request):
    if not request.user.is_authenticated:
        return {}
    return {"organization_name": current_settings(request=request).organization_name}


def navigation(request):
    user = request.user
    if not user.is_authenticated:
        return {}
    role = user.role
    items = [
        (_("Главная"), "home"),
        (_("Мои задачи"), "plan:tasks") if role in {Role.DEPT_HEAD, Role.STAFF, Role.OFFICIAL} else None,
        (_("Мероприятия"), "plan:index"),
        (_("Проверка"), "review") if role == Role.DSK else None,
        (_("Календарь"), "calendar"),
        (_("Контакты"), "contacts"),
        (_("Отчёты и выгрузка"), "exports") if role in {Role.DSK, Role.LEADERSHIP} else None,
        (_("Импорт"), "imports") if role == Role.DSK else None,
        (_("Администрирование"), "adminpanel:users") if role == Role.ADMIN else None,
        (_("Периоды"), "adminpanel:periods") if role == Role.DSK else None,
        (_("Журнал аудита"), "adminpanel:audit") if role == Role.DSK else None,
    ]
    notifications = visible_notifications(user, include_digest_entries=False)
    return {
        "navigation": [item for item in items if item],
        "is_admin_role": role == Role.ADMIN,
        "can_manage_periods": role in {Role.ADMIN, Role.DSK},
        "can_manage_contacts": role in {Role.ADMIN, Role.DSK},
        "notification_unread_count": notifications.filter(read_at__isnull=True).count(),
        "latest_notifications": latest_notifications(user, notifications),
    }
