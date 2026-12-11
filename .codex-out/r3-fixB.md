**Status:** Round 3B production-readiness changes are implemented.

**Files changed**

- `apps/`, `config/`, and `templates/` add audited admin bootstrap, preflight, health probes, queue monitoring, structured logs, retention, upload limits, private file permissions, session expiry, and optional mail preference links.
- [deploy/](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/deploy) adds nginx, Gunicorn, systemd, cron, and paired backup and restore scripts.
- [README.md](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/README.md), `.env.example`, and the npm manifests document the release and recovery procedures and pin Node 25.

**Verification:** All 225 Django tests passed. `npm run build` passed. `makemigrations --check` found no changes. Production `preflight`, `check --deploy`, and manifest `collectstatic` passed with synthetic settings. Fresh SQLite migration and `seed_demo --reset` produced 40 events and 5 attachments. Backup and restore scripts passed fixture tests.

**Pending:** The sandbox blocked PostgreSQL startup at shared-memory allocation. Live PostgreSQL, nginx, systemd, SMTP delivery, and the end-to-end restore drill remain unverified.