**Phase 3 complete.** The dashboard uses role-scoped analytics, exports run through the DB queue, and ДСК can preview and commit XLSX and DOCX imports. Deadline reminders and weekly digests are ready for cron.

**Files changed**

- `apps/analytics/`, `frontend/charts/dashboard.js`, and `templates/dashboard/` for KPIs, charts, filters, and deadlines.
- `apps/exports/`, `apps/imports/`, and their templates and migrations for private downloads and transactional imports.
- `apps/notifications/` for scheduled commands, with shared updates to routing, jobs, report workflow, and file storage.
- [README.md](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/README.md) and `.env.example` for Russian setup and production instructions.

**Verification**

- All **87 Django tests passed**. `npm run build` succeeded.
- `makemigrations --check` reported no changes. `check --deploy` passed with production settings.
- Migrations and `seed_demo --reset` succeeded against a fresh, isolated SQLite database.

Live PostgreSQL and browser acceptance remain unverified. Scheduling uses cron.