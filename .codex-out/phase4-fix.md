**Status**  
Fixed all 10 requested Phase 4 findings. Regression tests reproduced each finding before the fixes. `DEBUG` now defaults to `False`, and startup requires a generated `SECRET_KEY` of at least 50 characters in production.

**Files changed**

- `config/settings.py`, `manage.py`, `.env.example`, and `README.md`
- `apps/imports/`, `apps/reports/workflow.py`, and `apps/core/ratelimit.py`
- `apps/notifications/`, `apps/accounts/`, `apps/core/jobs.py`, `apps/core/enums.py`, and the notification bell template
- `apps/adminpanel/`, `apps/plan/`, and `apps/exports/`, including the export list template
- Two migrations and regression tests in the affected apps and `apps/core/tests/security/`

**Verification**

- `.venv/bin/python manage.py test` passed all **105 tests**.
- `npm run build` passed.
- `makemigrations --check` found no changes.
- `check --deploy` passed with production settings and no warnings.
- `migrate` and `seed_demo --reset` passed on an isolated local SQLite database.

**Compatibility and exclusions**  
Legacy exports without recorded sources require regeneration. Legacy queued mail, digests, and personal reminders without source records are skipped or hidden. The incomplete OOXML package finding was skipped as requested. No commit, push, deployment, or browser launch was performed.