from apps.core.authz import has_role
from apps.core.enums import Role


def can_export(user, obj=None):
    return has_role(user, Role.DSK, Role.LEADERSHIP) and (obj is None or obj.user_id == user.pk)
