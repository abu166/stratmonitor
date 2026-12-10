from apps.core.authz import has_role
from apps.core.enums import Role


def can_view_audit_log(user, obj=None):
    return has_role(user, Role.ADMIN, Role.DSK)
