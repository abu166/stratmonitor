Read AGENTS.md and docs/SPEC.md first, then .codex-out/r4-perf.md (the review you must act on). The benchmark
script is .codex-out/r4-perf/bench.py. Do not git commit/push. Do not launch a browser.
Implement fixes 1-8 from the review:
1. Export authorization via Exists/indexed source rows; list and download must not scale with attachment count.
2. Event journal: event->audit link table (backfill migration from existing lookup paths, written by the audit
   append service), index (event_id, -created_at, -id), select_related, paginated.
3. Global audit: action choices from AuditAction, Almaty-day timestamp ranges instead of __date, composite index
   (action, -created_at, -id), keyset (created_at,id) pagination with «Новее/Старее» links.
4. Dashboard: aggregates in SQL (values().annotate with filtered Count), urgent deadlines limited in SQL.
   The numbers must stay exactly equal to the current implementation: add a test comparing old vs new results on
   a seeded dataset with missing reports, multiple periods and units before deleting the old code path.
5. Import preview: no per-row queries (Exists annotation, prefetch to_attr); preview build and commit run in the
   job queue for large files (>200 rows) with a progress/waiting page; small files stay synchronous.
6. Export workers stream (iterator(chunk_size=500), openpyxl write_only, docx built without holding all ORM
   objects); attachment size preflight with a clear Russian error if the ZIP would exceed EXPORT_ZIP_MAX_BYTES
   (setting, default 2 GiB); separate job queue name for exports so mail is not delayed (worker --queue option,
   systemd unit in deploy/ for the export worker, README).
7. Chat: Exists-based participant check, polling pauses when document.hidden, jittered interval, rendered history
   bounded with «Показать ранее».
8. Calendar: each deadline once, busy days collapse to «ещё N» linking to a paginated agenda list; notification
   bell digest limited; event card documents filtered by selected period and paginated.
Add assertNumQueries tests for: dashboard, events list, event detail, review queue, audit list, export list,
export download, chat thread, calendar month — each must be constant regardless of data size (test with 2 sizes).
Re-run the benchmark script (adapt if needed) and put before/after numbers in .codex-out/r4-perf-after.md.
Finish: tests green, makemigrations --check clean, npm run build OK. Reply <=40 lines with before/after table of the
worst 10 operations.
