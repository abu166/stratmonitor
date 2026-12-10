Read AGENTS.md and docs/SPEC.md first and follow them strictly. Do not git commit/push. Do not launch a browser. At the end reply in <=40 lines: status, files changed, test summary, npm run build result, anything not done.

TASK — Round 3, fix run C: strengthen the test suite. Evidence: `.codex-out/r3-tests.md` sections P1 and
P2 (P0 was handled in run A). For every SPEC §2.1–2.3 rule and §7 requirement listed there as weak or
missing proof, add or tighten tests so that they would FAIL if the rule broke: assert persisted DB state
and absence of side effects (no rows created/changed, no files written, no notifications/jobs queued, no
audit rows) for forbidden actions, not just status codes; assert leaked fields are absent from response
bodies/JSON; independent subtests with fresh fixtures; frozen clock (`unittest.mock.patch` of
`django.utils.timezone.now` or an injected clock) for all date-boundary tests (midnight Almaty, week
boundaries, 30.09/01.10, 31.12/01.01); remove SQLite-only assumptions. Add the listed missing negative
tests (OOXML wrong content types incl. macro declarations, import stale mapping / changed headers /
missing plan-period, deactivation between enqueue and delivery, queryset update / bulk upsert rejection,
stale-claim completion and mail exception retry, edits/deletions verifying persisted values).
Do not change application behaviour except to fix real bugs the new tests expose — list any such bug
explicitly in your reply. Keep the full suite under ~30 s.

Finish: `.venv/bin/python manage.py test` green, `npm run build` OK.

ALSO (bug found by the coordinator in a live restore drill on PostgreSQL 17):
- `deploy/backup/stratmonitor-restore.sh` calls `pg_restore --single-transaction ... "$pair/database.dump"`
  without `--dbname`; pg_restore does NOT read PGDATABASE for the target and fails with
  "one of -d/--dbname and -f/--file must be specified". Pass `--dbname="$PGDATABASE"` (connection params
  from PG* env). Extend the backup/restore fixture tests so they assert the restore invocation targets
  the isolated *_restore database (e.g. stub pg_restore on PATH that records its argv and fails without
  --dbname/-d). Review backup.sh/postgres.sh for any similar assumption.
