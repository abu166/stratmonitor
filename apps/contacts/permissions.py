from apps.core.authz import has_role
from apps.core.enums import Role


def can_manage_important_contact(user, obj=None):
    return has_role(user, Role.ADMIN, Role.DSK)
