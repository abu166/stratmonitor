**Round 2, fix run A is complete.** All 12 items have regression coverage, including the six-role route smoke test and concurrent SQLite submission.

**Files changed**

- [Reports and obligations](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/reports), plus their dashboard, calendar, event list, task, and export consumers.
- [Jobs](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/apps/core/jobs.py), notification delivery, and export recovery.
- Plan and period write validation, portable migrations and indexes, regression tests, templates, and production configuration.

**Verification**

- `.venv/bin/python manage.py test` passed all **136 tests**.
- `npm run build` passed for CSS and JavaScript.
- `makemigrations --check` reported no changes. `check --deploy` reported no issues with production PostgreSQL settings.
- Fresh SQLite migration, two demo resets, and a populated SQLite upgrade passed.

**Limits** — A live PostgreSQL migration was outside verification. Legacy reports with insufficient deadline history can retain their recorded late flag without an exact delay. SMTP delivery can repeat if a worker exits after sending but before recording completion. No commits, pushes, deployments, or browser launches.