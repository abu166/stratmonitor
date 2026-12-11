Read AGENTS.md and docs/SPEC.md first, then .codex-out/r5-security.md and .codex-out/r5-code.md (P1 section).
Do not git commit/push. Do not launch a browser. UI in Russian, code in English.
Fix all seven security findings in r5-security.md (1 audit mobile redaction + phone_mobile_changed flag; 2 «Обмен»
import bound to a server-validated plan selection shown in preview and rechecked at commit; 3 reload+lock actor and
re-run visible_to()+authorize() inside every write transaction — reports/updates, chat send, event edit, assignment
changes, attachment delete, profile — using the documented lock order, with a PostgreSQL-only test for one path and
SQLite tests for the rest; 4 storage deletion confined with directory file descriptors and O_NOFOLLOW (portable
fallback documented for non-POSIX), same for export workspace cleanup; 5 password-link jobs carry issuing actor and
recheck can_manage_user at send time (CLI bootstrap = explicit system origin); 6 import preview gives identical
outcome for hidden/deleted codes and unused codes, without revealing hidden records; 7 event journal omits IP and
user agent).
Also code review P1 items: (1) separate counts of saved reports and missing obligations in the shared aggregates and
in dashboard/Excel/Word summaries; (2) covered by 3 above; (3) event-list overdue filter uses the shared obligation
predicate from apps/reports/obligations.py, document the no-period fallback; (4) profile preferences and import
mapping protected by revision check.
Tests for each. Finish: .venv/bin/python manage.py test green, makemigrations --check clean, npm run build OK.
Reply <=30 lines.
