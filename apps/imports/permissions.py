from apps.core.authz import has_role
from apps.core.enums import Role


def can_import(user, batch=None):
    return has_role(user, Role.DSK) and (batch is None or batch.user_id == user.pk)
