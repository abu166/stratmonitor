Read AGENTS.md and docs/SPEC.md first. REVIEW ONLY: do not modify tracked files (scratch only under .codex-out/r4-int/).
Goal: DATA INTEGRITY AND CONCURRENCY review for PostgreSQL production with several gunicorn workers, a job
worker and cron.
Check every state-changing path (report save/submit/resubmit, DSK review return/accept, set status, deadline
extension, import apply, export job, attachment upload/delete, event create/edit/archive, period create/close,
user create/deactivate/role change, chat send/read markers, calendar events, notifications read, settings).
Look for: lost updates when two people edit the same report/event (needs optimistic version field or
select_for_update), double-submit from a double click or two tabs, races between staff resubmit and DSK
review, status set on a stale report version, import applying twice or partially (atomic? idempotent?),
job worker double-claiming a job (select_for_update(skip_locked=True) on PostgreSQL; behaviour on SQLite),
cron jobs overlapping (deadline ladder sending the same reminder twice — unique constraint on sent markers?),
missing DB constraints (unique together, check constraints, NOT NULL, on_delete choices that cascade-delete
history or evidence), files written to disk but transaction rolled back (orphans) or DB row without file,
counters/derived fields that can drift, audit log written outside the transaction, timezone bugs at period
boundaries (Asia/Almaty, aware datetimes vs dates), money/percent rounding in the plan index.
For each finding: path:line, the concrete interleaving or input that breaks it, severity, and the exact fix
(constraint/migration, lock, version check with a user-facing Russian message, transaction.on_commit, etc.).
Final reply <=90 lines.
