Implemented fixes 1–8. The SQL dashboard matched the legacy calculations, and all nine requested routes held their query counts across both dataset sizes.

| Ten slowest baseline operations | Before, SQL / ms | After, SQL / ms |
|---|---:|---:|
| DOCX generation | 25 / 18,992.4 | 77 / 32,240.9 |
| DOCX download | 36 / 14,549.8 | 5 / 67.6 |
| ZIP download | 36 / 13,907.5 | 5 / 34.4 |
| XLSX download | 36 / 13,749.6 | 5 / 76.7 |
| Export list, 3 completed | 42 / 13,695.4 | 12 / 73.8 |
| ZIP generation | 25 / 11,526.4 | 120 / 37,710.8 |
| XLSX generation | 25 / 7,251.4 | 116 / 32,219.3 |
| XLSX preview request, 5,000 rows | 79 / 1,592.0 | 12 / 11.1 |
| DOCX preview request, 400 rows | 23 / 304.6 | 12 / 5.5 |
| Dashboard | 19 / 240.2 | 19 / 65.9 |

Export generation took longer by wall time in the rerun. The preview rows measure request latency. The full report includes separate import worker timings and export process CPU times. [Benchmark report](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/.codex-out/r4-perf-after.md)

The calendar previews four entries per day, and the notification bell previews three entries per digest.

The SQLite suite ran 318 tests with two PostgreSQL-only skips. `makemigrations --check`, `npm run build`, and the production deployment configuration check passed. PostgreSQL startup was blocked by the sandbox’s shared-memory restriction.