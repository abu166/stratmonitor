**Status:** Round 3 run C is complete. The strengthened tests check persisted state, forbidden side effects, private data in responses, Almaty date boundaries, and the listed import, upload, and worker failure cases.

**Files changed:** Test modules across accounts, adminpanel, analytics, calendar, chat, core, exports, imports, plan, and reports, plus [stratmonitor-restore.sh](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/deploy/backup/stratmonitor-restore.sh).

**Bug fixed:** `pg_restore` now receives `--dbname="$PGDATABASE"`. The fixture requires the explicit `drill_restore` target. The backup script’s `pg_dump` invocation can use `PGDATABASE` as configured.

**Verification:** All 272 Django tests passed in 23.4 seconds. `npm run build`, the production deployment check, and the migration check passed.

**Outstanding:** Live PostgreSQL 17 verification was blocked by the sandbox’s shared-memory restriction. The restore fixture passed.