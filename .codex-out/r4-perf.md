The largest bottleneck was export authorization. Checking 15,000 attachment IDs took **13.0–14.5 seconds per download** on SQLite. The completed-export list incurred the same cost before rendering any download links.

## Before changes

Each cell is **SQL statements / wall ms**. Reads are medians of three warmed runs. Enqueue, preview generation, and workers are single runs. `†` means HTTP 403. `—` means no applicable measurement. Worker times exclude queue wait.

The temporary SQLite fixture had 40 units, 600 users, 400 events, 8,000 reports, 15,000 attachments, 200,000 audit rows, 50,000 messages, and 100,000 notifications. The schema allows two periods per year, so the five-year plan used 20 schema-valid periods with synthetic historical padding. ZIP timings used 327-byte PDFs. These are serial local timings. Analytics renders within the dashboard, notifications use the shared bell, and chat has per-event message lists. The selected thread had 5,113 messages and was accessible to all six test accounts, including admin as an observer.

| Page or operation | dsk | admin | leader | rector | head | staff |
|---|---:|---:|---:|---:|---:|---:|
| Dashboard / analytics | 19 / 240.2 | 19 / 235.8 | 19 / 235.2 | 19 / 68.1 | 19 / 41.0 | 19 / 67.8 |
| Dashboard, unit and period | 21 / 38.4 | 21 / 38.8 | 21 / 38.7 | 21 / 31.4 | 21 / 43.0 | 21 / 44.6 |
| Events, page 1 | 14 / 20.9 | 14 / 19.8 | 14 / 20.4 | 14 / 23.6 | 14 / 22.7 | 14 / 25.9 |
| Events, filtered page 2 | 15 / 23.0 | 15 / 21.6 | 15 / 22.0 | 15 / 25.1 | 15 / 22.2 | 15 / 27.0 |
| Events, unit and period | 16 / 22.4 | 16 / 22.0 | 16 / 21.2 | 16 / 23.6 | 16 / 24.3 | 16 / 27.0 |
| Event detail, default tab | 16 / 13.7 | 17 / 12.9 | 16 / 11.2 | 18 / 16.3 | 18 / 16.9 | 18 / 17.9 |
| Report form, selected period | 16 / 13.5 | 17 / 12.6 | 16 / 11.4 | 18 / 17.7 | 18 / 16.8 | 18 / 17.5 |
| Event history | 17 / 15.2 | 18 / 15.9 | 17 / 13.9 | 18 / 19.5 | 18 / 18.6 | 18 / 18.4 |
| Event documents | 16 / 16.6 | 17 / 17.5 | 16 / 16.4 | 18 / 20.8 | 18 / 20.3 | 18 / 20.8 |
| Event journal | 16 / 171.3 | 17 / 171.5 | 16 / 172.3 | 17 / 171.9 | 17 / 173.2 | 17 / 175.8 |
| Review queue | 12 / 16.5 | 5 / 6.0 † | 5 / 5.8 † | 5 / 7.8 † | 5 / 7.7 † | 5 / 8.1 † |
| Review, unit and period | 15 / 16.1 | 5 / 5.9 † | 5 / 5.9 † | 5 / 8.2 † | 5 / 7.4 † | 5 / 7.9 † |
| My tasks | 5 / 6.4 † | 5 / 5.8 † | 5 / 5.7 † | 16 / 35.1 | 16 / 34.9 | 16 / 35.6 |
| Calendar month | 15 / 54.8 | 15 / 54.7 | 15 / 55.5 | 15 / 27.9 | 15 / 21.9 | 15 / 27.0 |
| Chat thread, latest list | 15 / 14.2 | 16 / 13.7 | 15 / 13.3 | 16 / 18.4 | 16 / 17.1 | 16 / 17.4 |
| Chat thread, older list | 15 / 14.0 | 16 / 13.6 | 15 / 13.2 | 16 / 18.4 | 16 / 17.7 | 16 / 18.0 |
| Chat poll, idle | 5 / 2.0 | 5 / 2.6 | 5 / 2.4 | 5 / 4.2 | 5 / 3.9 | 5 / 4.1 |
| Chat poll, 100 messages | 5 / 9.1 | 5 / 9.6 | 5 / 9.2 | 5 / 10.9 | 5 / 11.2 | 5 / 11.0 |
| Contacts, staff page 2 | 9 / 10.3 | 9 / 10.1 | 9 / 10.0 | 9 / 12.3 | 9 / 11.8 | 9 / 11.8 |
| Contacts, units | 9 / 9.8 | 9 / 9.3 | 9 / 9.1 | 9 / 11.0 | 9 / 11.0 | 9 / 11.0 |
| Contacts, important numbers | 9 / 8.4 | 9 / 7.8 | 9 / 7.9 | 9 / 9.9 | 9 / 9.6 | 9 / 9.4 |
| Notification bell data | 2 / 3.5 | 2 / 3.2 | 2 / 3.3 | 2 / 5.4 | 2 / 5.4 | 2 / 5.1 |
| Admin users, page 2 | 5 / 6.7 † | 9 / 12.2 | 5 / 6.0 † | 5 / 8.4 † | 5 / 7.9 † | 5 / 8.3 † |
| Audit, page 1 | 11 / 95.2 | 11 / 85.4 | 5 / 6.1 † | 5 / 7.9 † | 5 / 8.1 † | 5 / 7.6 † |
| Audit, date and action | 11 / 195.1 | 11 / 196.3 | 5 / 5.6 † | 5 / 8.6 † | 5 / 7.9 † | 5 / 8.1 † |
| Audit, page 7,000 | 11 / 141.9 | 11 / 144.6 | 5 / 5.8 † | 5 / 8.0 † | 5 / 8.1 † | 5 / 8.2 † |
| Export list, empty | 10 / 12.3 | 5 / 5.9 † | 10 / 11.2 | 5 / 8.4 † | 5 / 7.5 † | 5 / 8.0 † |
| Export list, three completed | 42 / 13695.4 | — | 42 / 13150.5 | — | — | — |
| XLSX enqueue | 14 / 6.9 | 5 / 14.3 † | 14 / 6.6 | 5 / 13.6 † | 5 / 9.5 † | 5 / 10.3 † |
| XLSX worker | 25 / 7251.4 | — | 25 / 7177.8 | — | — | — |
| XLSX download | 36 / 13749.6 | — | 36 / 13282.4 | — | — | — |
| DOCX enqueue | 11 / 5.4 | 5 / 13.6 † | 11 / 6.0 | 5 / 17.4 † | 5 / 9.5 † | 5 / 10.5 † |
| DOCX worker | 25 / 17792.4 | — | 25 / 18992.4 | — | — | — |
| DOCX download | 36 / 13032.4 | — | 36 / 14549.8 | — | — | — |
| ZIP enqueue | 11 / 6.2 | 5 / 13.8 † | 11 / 5.9 | 5 / 12.5 † | 5 / 9.7 † | 5 / 10.3 † |
| ZIP worker | 25 / 11526.4 | — | 25 / 10983.4 | — | — | — |
| ZIP download | 36 / 13907.5 | — | 36 / 13321.1 | — | — | — |
| Import list, empty | 8 / 8.6 | 5 / 6.0 † | 5 / 5.6 † | 5 / 8.1 † | 5 / 7.6 † | 5 / 8.5 † |
| XLSX preview build, 400 rows | 26 / 152.3 | 5 / 15.0 † | 5 / 8.9 † | 5 / 9.2 † | 5 / 9.1 † | 5 / 8.6 † |
| XLSX preview page, 400 rows | 12 / 13.6 | 5 / 6.1 † | 5 / 5.8 † | 5 / 7.7 † | 5 / 7.7 † | 5 / 7.7 † |
| XLSX preview build, 5,000 rows | 79 / 1592.0 | 5 / 9.0 † | 5 / 8.8 † | 5 / 9.3 † | 5 / 8.6 † | 5 / 9.4 † |
| XLSX preview page, 5,000 rows | 12 / 16.9 | 5 / 5.8 † | 5 / 5.6 † | 5 / 8.3 † | 5 / 7.9 † | 5 / 8.0 † |
| DOCX preview build, 400 rows | 23 / 304.6 | 5 / 6.7 † | 5 / 6.4 † | 5 / 8.1 † | 5 / 8.3 † | 5 / 7.9 † |
| DOCX preview page, 400 rows | 12 / 13.4 | 5 / 6.1 † | 5 / 5.8 † | 5 / 8.3 † | 5 / 7.5 † | 5 / 7.9 † |

## Prioritized fixes

1. **P0 · Export authorization.** Replace `event_report__event__in=events` with `Exists(events.filter(pk=OuterRef("event_report__event_id")))` on the attachment queryset. The read-only probe returned the same 500 IDs and switched SQLite to attachment primary-key lookups. To eliminate the 30 batches, persist indexed export-source rows and check for missing, deleted, or invisible sources with `NOT EXISTS` for both list and download. [exports/permissions.py:13](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/exports/permissions.py:13)
2. **P0 · Event journal.** The JSON `OR` forces a scan for the paginator count on every event. Backfill a separate event-to-audit table from both existing lookup paths, insert links with each audit append, and index `(event_id, -created_at, -audit_id)`. Read through that table with `select_related("audit__user")` and cursor pagination. [plan/queries.py:67](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/plan/queries.py:67) · [audit/services.py:8](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/audit/services.py:8)
3. **P1 · Global audit.** Use `AuditAction.choices` to eliminate the full-table `DISTINCT`. Replace `created_at__date` with an Almaty midnight-to-next-midnight timestamp range, add `("action", "-created_at", "-id")`, and paginate on `(created_at, id)` to remove deep `OFFSET`. The range probe used the existing timestamp index. [adminpanel/views.py:84](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/adminpanel/views.py:84) · [audit/models.py:57](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/audit/models.py:57)
4. **P1 · Dashboard.** Replace the 8,000-object timeline loop with `.values("reporting_period_id").annotate(...)` and filtered `Count`s for assessed, done, and partial. The grouped probe matched all 20 indices. For current KPIs, use a period-filtered left join to preserve missing reports, aggregate by direction and department assignment, and fetch the first 25 urgent deadlines in SQL. [analytics/queries.py:104](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/analytics/queries.py:104) · [analytics/queries.py:138](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/analytics/queries.py:138)
5. **P1 · Import preview.** A 400-row target-change probe used **405 queries** and a status-only probe used **304**. Annotate `has_actual=Exists(...)` over reports with numeric or binary actuals, and prefetch assignment IDs to a `to_attr` for `_plan_changes`. Queue preview generation with the batch ID and mapping revision, recheck ownership and revision in the worker, and keep the existing paginated GET. The commit also runs synchronously and can use the queue with its revision check and atomic transaction. [imports/preview.py:157](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/imports/preview.py:157) · [imports/views.py:81](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/imports/views.py:81)
6. **P1 · Export worker memory.** Stream scoped report and attachment projections with `.iterator(chunk_size=500)`. Use `Workbook(write_only=True)` and `WriteOnlyCell` with `SafeCell`. Stream large DOCX table XML into the package. ZIP already copies file bytes in 1 MiB chunks. Preflight attachment `Sum("size")` before building its workbook, and give export jobs a dedicated worker so an 18-second DOCX cannot delay mail in the same loop. [exports/data.py:43](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/exports/data.py:43) · [exports/excel.py:62](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/exports/excel.py:62) · [exports/word.py:48](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/exports/word.py:48) · [exports/archive.py:59](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/exports/archive.py:59) · [run_worker.py:43](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/core/management/commands/run_worker.py:43)
7. **P2 · Chat and detail permissions.** Annotate participant access with `Exists` on the already-visible event lookup, preserving 404 for hidden events and 403 for visible nonparticipants. Reuse the scoped lookup on the event card too. Pause polling in hidden tabs, jitter the interval, and bound rendered history. At one active tab per user, 600 users imply 40 polls and roughly 200 SQL statements per second. [chat/views.py:17](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/chat/views.py:17) · [plan/views.py:42](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/plan/views.py:42) · [event-chat.js:9](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/frontend/modules/event-chat.js:9)
8. **P2 · Bound secondary lists.** The all-event calendar returned 293 KB of HTML. Render each deadline once and link busy days to a paginated agenda. Limit digest entries in the bell and paginate the full digest. Filter event documents to a selected period and paginate attachment names with their versions. [calendar/index.html:18](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/templates/calendar/index.html:18) · [notifications/permissions.py:19](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/notifications/permissions.py:19) · [reports/card.py:71](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/reports/card.py:71)

Visibility is SQL-scoped through `visible_to()`. The ordinary paginated screens showed no template-loop N+1 in the traces. Migrations already cover unit assignments, period/status, period/deadline override, live event deadlines, recipient/read state, notification recency, and audit timestamps. Chat uses an ID cursor and SQLite found an indexed `(event_id, rowid)` range. The period-filtered review plan used the general state queue index, and its 16 ms result puts a period-leading queue index below the fixes above. [Visibility](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/plan/visibility.py:16) · [SQLite query plans](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/.codex-out/r4-perf/plans.json)

The tracked working tree is clean and the temporary fixture was removed. [Benchmark script](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/.codex-out/r4-perf/bench.py) · [239 measurements](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/.codex-out/r4-perf/results.json) · [SQL traces](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/.codex-out/r4-perf/sql.json) · [Alternative query plans](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/.codex-out/r4-perf/alternative-plans.json)