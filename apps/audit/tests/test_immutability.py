from django.core.exceptions import PermissionDenied
from django.db.models.deletion import ProtectedError
from django.test import TestCase

from apps.audit.models import AuditLog
from apps.core.tests.factories import make_audit, make_user


class AuditImmutabilityTests(TestCase):
    def test_model_queryset_and_base_manager_reject_mutation(self):
        entry = make_audit()
        entry.action = "update"
        for operation in (
            entry.save, entry.delete, entry.save_base,
            lambda: AuditLog.objects.filter(pk=entry.pk).update(action="update"),
            lambda: AuditLog.objects.bulk_update([entry], ["action"]),
            lambda: AuditLog.objects.filter(pk=entry.pk).delete(),
            lambda: AuditLog._base_manager.filter(pk=entry.pk).update(action="update"),
            lambda: AuditLog.objects.all()._raw_delete("default"),
            lambda: AuditLog.objects.bulk_create(
                [entry], update_conflicts=True, update_fields=["action"], unique_fields=["pk"],
            ),
        ):
            with self.subTest(operation=operation), self.assertRaises(PermissionDenied):
                operation()
        entry.refresh_from_db()
        self.assertEqual(entry.action, "create")

    def test_deleting_actor_cannot_mutate_audit(self):
        user = make_user()
        entry = make_audit(user=user)
        with self.assertRaises(ProtectedError):
            user.delete()
        entry.refresh_from_db()
        self.assertEqual(entry.user, user)
