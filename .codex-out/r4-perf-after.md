# Round 4 performance verification

Each cell shows SQL statements / wall milliseconds. Reads are medians of three warmed requests. Enqueue requests and workers are single runs. Workers exclude queue time. The ten operations are ranked by their slowest successful baseline measurement across roles, and each comparison uses the same role.

The disposable SQLite fixture had 40 departments, 600 users, 400 events, 8,000 reports over 20 periods, 15,000 attachments, 200,000 audit entries, 50,000 messages, and 100,000 notifications. The after run followed a signed cursor to the same position as baseline audit page 7,000. The export section was repeated on a fresh fixture after tuning the streaming builders. Export requests supply the required form token, and export download measurements include reading the response body.

## Ten slowest baseline operations

| Operation | Role | Before | After |
|---|---|---:|---:|
| DOCX generation | leader | 25 / 18,992.4 | 77 / 32,240.9 |
| DOCX download | leader | 36 / 14,549.8 | 5 / 67.6 |
| ZIP download | dsk | 36 / 13,907.5 | 5 / 34.4 |
| XLSX download | dsk | 36 / 13,749.6 | 5 / 76.7 |
| Export list, 3 completed | dsk | 42 / 13,695.4 | 12 / 73.8 |
| ZIP generation | dsk | 25 / 11,526.4 | 120 / 37,710.8 |
| XLSX generation | dsk | 25 / 7,251.4 | 116 / 32,219.3 |
| XLSX preview request, 5,000 rows | dsk | 79 / 1,592.0 | 12 / 11.1 |
| DOCX preview request, 400 rows | dsk | 23 / 304.6 | 12 / 5.5 |
| Dashboard | dsk | 19 / 240.2 | 19 / 65.9 |

## Other reviewed paths

| Operation | Role | Before | After |
|---|---|---:|---:|
| Event journal | dsk | 16 / 171.3 | 14 / 28.0 |
| Global audit, first page | dsk | 11 / 95.2 | 9 / 73.8 |
| Global audit, date and action | admin | 11 / 196.3 | 9 / 52.3 |
| Global audit, position 174,975 | admin | 11 / 144.6 | 9 / 66.8 |
| Dashboard, period and department | dsk | 21 / 38.4 | 21 / 53.4 |
| Calendar month | dsk | 15 / 54.8 | 15 / 67.8 |
| Chat poll, idle | staff | 5 / 4.1 | 4 / 5.9 |
| Chat thread | staff | 16 / 17.4 | 14 / 18.1 |
| Event documents | dsk | 16 / 16.6 | 18 / 15.6 |
| Shared bell with a 400-entry digest | dsk | 10 / 21.0 | 10 / 28.9 |
| Import preview, target-change branch | dsk | 405 / 176.7 | 6 / 122.1 |
| Import preview, status-only branch | dsk | 304 / 114.3 | 6 / 215.8 |

The DSK calendar response shrank from 293,460 to 53,612 bytes.

## Queued preview work

The baseline preview requests built the preview synchronously. The after request schedules a job. The waiting page and worker are measured separately.

| Format and rows | Before request | After enqueue | After wait page | After worker |
|---|---:|---:|---:|---:|
| XLSX, 400 | 26 / 152.3 | 15 / 10.1 | 9 / 8.5 | 27 / 163.7 |
| XLSX, 5,000 | 79 / 1,592.0 | 12 / 11.1 | 9 / 13.0 | 83 / 2,084.3 |
| DOCX, 400 | 23 / 304.6 | 12 / 5.5 | 9 / 8.5 | 27 / 625.2 |

## Export worker process CPU

The isolated workers stream report and attachment rows, and the final wall measurements capture the time spent waiting for CPU and I/O. Process CPU time is included because the rerun showed a larger wall-to-CPU gap.

| Worker | Role | Before CPU ms | After CPU ms |
|---|---|---:|---:|
| DOCX generation | leader | 18,832.6 | 7,071.5 |
| ZIP generation | dsk | 9,953.9 | 16,902.0 |
| XLSX generation | dsk | 7,085.5 | 11,195.3 |

## Verification

- The dashboard SQL results matched the legacy path on a seeded fixture with missing reports, multiple periods, overlapping department assignments, and status and department filters.
- Query counts stayed fixed at both tested sizes for the dashboard, events list, event detail, review queue, global audit, export list and download, chat thread, and calendar month. The export fixture grew from 2 to 522 attachments.
- The SQLite suite ran 318 tests with 2 PostgreSQL-only skips. The migration check, frontend build, and production configuration check passed. PostgreSQL startup was blocked by the sandbox’s shared-memory restriction.

[Baseline results](r4-perf/results.json) · [After results](r4-perf/after/results.json) · [After SQL traces](r4-perf/after/sql.json) · [After plans](r4-perf/after/plans.json)

## Export regression fix

The DSK workers reused the disposable SQLite fixture from `r4-perf/bench.py` with 400 events, 8,000 reports, and 15,000 attachments. Timings are medians of two pre-fix runs and three fixed runs per format. A separate cold ZIP run checked first-job SQL. Wall and CPU exclude queue time and profiling overhead.

| Worker | Original baseline SQL / CPU s / wall s | Round 4B SQL / CPU s / wall s | Matched pre-fix SQL / CPU s / wall s | Fixed SQL / CPU s / wall s |
|---|---:|---:|---:|---:|
| XLSX | 25 / 7.09 / 7.25 | 116 / 11.20 / 32.22 | 116 / 6.54 / 8.18 | 26–27 / 3.17 / 3.19 |
| ZIP | 25 / 9.95 / 11.53 | 120 / 16.90 / 37.71 | 120 / 9.27 / 11.00 | 29–30 / 5.09 / 5.17 |

- The pre-fix SQL trace showed 16 executor prefetch batches and 38 attachment-source inserts. Executor names now stream in event order alongside report rows. Source links use bounded bulk inserts sized to the database parameter limit. Exports exceeding a source batch still need another insert.
- Separate `cProfile` runs identified per-cell allocation, named-style assignment, and date rendering as major XLSX costs. Reusing styled cells cut named-style assignments from 218,534 to 86 for XLSX and from 233,535 to 88 for ZIP's embedded workbook. Every value still passes through `SafeCell`. ZIP sums stored sizes while planning entry names and continues to stream evidence bytes.
- The query regression test held counts steady from 2 to 502 reports and 1 to 450 evidence files. The connection regression check verifies that consuming the export download lets Django's test client close the response without closing the shared test connection.
- SQLite ran 319 tests with two PostgreSQL-only skips. The migration check, frontend build, and production configuration check passed. PostgreSQL execution was unavailable in the sandbox.
