from django.db.models import Q

from apps.accounts.models import User
from apps.core.enums import Role

from .visibility import assignment_types


def executor_users(event, *, assignments=None):
    department_type, user_type = assignment_types()
    if assignments is None:
        assignments = event.assignees.values("assignable_type_id", "assignable_id", "responsible_user_id")
    departments, officials = set(), set()
    responsible = Q(pk__in=[])
    for row in assignments:
        if row["assignable_type_id"] == department_type.pk:
            departments.add(row["assignable_id"])
            if row["responsible_user_id"]:
                responsible |= Q(pk=row["responsible_user_id"], department_id=row["assignable_id"])
        elif row["assignable_type_id"] == user_type.pk:
            officials.add(row["assignable_id"])
    return User.objects.filter(is_active=True).filter(
        Q(role=Role.DEPT_HEAD, department_id__in=departments)
        | Q(role=Role.STAFF) & responsible
        | Q(role=Role.OFFICIAL, pk__in=officials)
    )
