Fixed the query-budget test’s double close. Django’s test client already closes the download when its stream is exhausted. The explicit second close triggered database cleanup inside the PostgreSQL test transaction. A SQLite-runnable regression check now catches that call.

On the same 8,000-report, 15,000-attachment fixture:

| Worker | SQL statements | CPU | Wall |
|---|---:|---:|---:|
| XLSX | 116 → 26–27 | 6.54s → 3.17s | 8.18s → 3.19s |
| ZIP | 120 → 29–30 | 9.27s → 5.09s | 11.00s → 5.17s |

Both exports beat the original CPU baseline and still stream rows and evidence. Source-link writes remain batched, so exports beyond the tested batch size can issue additional inserts. [Benchmark and profile findings](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/.codex-out/r4-perf-after.md:69)

The SQLite suite ran 319 tests with two PostgreSQL-only skips. Migration, frontend build, and deployment checks passed. PostgreSQL execution was unavailable in the sandbox.