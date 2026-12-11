from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import TestCase
from django.urls import reverse

from apps.audit.models import EventAuditLink
from apps.audit.services import AuditLogger
from apps.core.enums import AuditAction, Role
from apps.core.tests.factories import make_audit, make_event, make_report, make_user


class EventAuditLinkTests(TestCase):
    def test_backfill_matches_both_legacy_paths_without_duplicate_links(self):
        one, two = make_event(), make_event()
        direct = make_audit(subject_id=str(one.pk))
        via_json = make_audit(subject_type="eventreport", subject_id="31", changes={"event_id": one.pk})
        numeric = make_audit(subject_type="eventreport", subject_id="32", changes={"event_id": float(one.pk)})
        both = make_audit(subject_id=str(one.pk), changes={"event_id": one.pk})
        cross = make_audit(subject_id=str(one.pk), changes={"event_id": two.pk})
        make_audit(subject_type="eventreport", changes={"event_id": str(one.pk)})
        migration = import_module("apps.audit.migrations.0004_eventauditlink_auditlog_audit_action_recent_and_more")
        migration.backfill_event_links(apps, SimpleNamespace(connection=connection))
        self.assertEqual(set(EventAuditLink.objects.values_list("event_id", "audit_id", "created_at")), {
            (one.pk, row.pk, row.created_at) for row in (direct, via_json, numeric, both, cross)
        } | {(two.pk, cross.pk, cross.created_at)})

    def test_event_journal_uses_appended_links_and_preserves_tab_on_cursor(self):
        user = make_user(role=Role.DSK)
        event = make_event(created_by=user)
        report = make_report(event)
        old = AuditLogger.record(AuditAction.REPORT_SAVED, report, actor=user, changes={"event_id": event.pk})
        for _ in range(26):
            AuditLogger.record(AuditAction.UPDATE, event, actor=user)
        self.client.force_login(user)
        journal = reverse("plan:detail", args=[event.pk])
        first = self.client.get(journal, {"tab": "journal"}).context["journal"]
        self.assertEqual(len(first["entries"]), 25)
        second = self.client.get(journal + first["older_url"]).context["journal"]
        self.assertEqual(len(second["entries"]), 2)
        self.assertEqual(second["entries"][-1]["pk"], old.pk)
