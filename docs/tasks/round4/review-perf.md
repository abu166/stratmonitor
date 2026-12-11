Read AGENTS.md and docs/SPEC.md first. REVIEW ONLY: do not modify tracked files (scratch scripts only under .codex-out/r4-perf/).
Goal: PERFORMANCE AND SCALE review for a real university: ~40 structural units, ~600 users, 5-year plan with
~400 events, quarterly + annual periods (~20 periods), ~8 000 report rows, ~15 000 attachments, 200 000 audit rows,
50 000 chat messages, 100 000 notifications.
Do: write a throwaway script (in .codex-out/r4-perf/) that builds such a dataset in a temporary SQLite DB
(use the ORM and bulk_create; settings override via env is fine), then for each role (dsk, admin, leader, rector,
head, staff) measure query count and wall time for every main page: dashboard, events list (with filters, paging),
event detail, report form, review queue (tasks), calendar month, chat list + thread + poll endpoint, contacts,
notifications, admin users list, audit log, analytics, and each export (xlsx/docx/zip) and import preview.
Look for: N+1 queries, unbounded querysets without pagination, Python-side filtering of visibility, per-row
permission checks hitting DB, missing DB indexes (check migrations for fields used in filter/order_by:
period, unit, status, deadline, created_at, recipient+read flag, chat thread+created_at, audit created_at),
exports building everything in memory, chat polling cost, dashboard aggregates computed in Python, template
loops that call queries, heavy work done in request instead of job queue.
Output: a table page -> role -> queries -> ms (before), then a prioritised list of concrete fixes with file:line
and the exact change (select_related/prefetch_related/annotate/index/pagination/streaming). Final reply <=90 lines.
