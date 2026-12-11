"""Inspect alternative ORM query shapes against a running benchmark's read-only fixture."""
import json
import sys
from decimal import Decimal
from datetime import timedelta
from pathlib import Path

import bench
from django.db.models import Count, Exists, OuterRef, Q
from apps.analytics.metrics import percentage
from apps.analytics.queries import DashboardQuery

database = Path(sys.argv[1]).resolve()
database.relative_to(bench.ARTIFACTS)
if not database.is_file():
    raise SystemExit(f"Missing fixture: {database}")
bench.settings.DATABASES["default"]["NAME"] = f"{database.as_uri()}?mode=ro"
user = bench.User.objects.get(email="dsk@perf.test")
period_start = bench.at(bench.timezone.localdate() - timedelta(days=30)).replace(hour=0)
events = bench.Event.objects.visible_to(user).order_by()
reports = bench.EventReport.objects.filter(event__in=events)
status = bench.ExecutionStatus
attached = bench.Attachment.objects.filter(deleted_at__isnull=True, pk__in=range(1, 501))
old = attached.filter(event_report__event__in=events).values_list("pk", flat=True)
new = attached.filter(Exists(events.filter(pk=OuterRef("event_report__event_id")))).values_list("pk", flat=True)
assert set(old) == set(new) and len(new) == 500
audit = bench.AuditLog.objects.filter(action=bench.AuditAction.UPDATE)
audit_old = audit.filter(created_at__date__gte=period_start.date())
audit_new = audit.filter(created_at__gte=period_start)
assert audit_old.count() == audit_new.count()
timeline = reports.values("reporting_period_id", "reporting_period__starts_on").annotate(
    assessed=Count("pk", filter=Q(execution_status__in=status.values)),
    done=Count("pk", filter=Q(execution_status=status.DONE)),
    partial=Count("pk", filter=Q(execution_status=status.PARTIAL)),
).order_by("reporting_period__starts_on")
assert len(timeline) == 20 and reports.count() == 8000
weight = Decimal(str(bench.settings.STRATMONITOR["partial_weight"]))
expected = [(p.pk, value) for p, value in DashboardQuery(user, {})._timeline(
    reports.select_related("reporting_period"), weight,
)]
actual = [(row["reporting_period_id"], percentage(row["done"] + weight * row["partial"], row["assessed"]))
          for row in timeline]
assert actual == expected
queries = {"export_500_ids_current": old, "export_500_ids_exists": new,
           "audit_date_current": audit_old[:25], "audit_date_range": audit_new[:25],
           "dashboard_timeline_grouped": timeline}
plans = {name: query.explain() for name, query in queries.items()}
(bench.ARTIFACTS / "alternative-plans.json").write_text(json.dumps(plans, indent=2))
print(json.dumps(plans, indent=2))
