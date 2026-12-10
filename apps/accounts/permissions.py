from apps.core.authz import has_role
from apps.core.enums import Role


def can_manage_user(user, obj=None):
    return has_role(user, Role.ADMIN)


def can_manage_department(user, obj=None):
    return has_role(user, Role.ADMIN)


def can_view_profile(user, obj):
    return user.is_authenticated and user.is_active and obj.pk == user.pk
