**Status:** Phase 1 complete. Implemented email authentication, role-based event visibility, append-only audit logging, administration screens, event management, and «Мои задачи».

**Files changed:** `.env.example`, `.gitignore`, `manage.py`, `config/`, `apps/` including migrations and tests, `templates/`, `frontend/`, and `package.json`.

**Verification**

- `.venv/bin/python manage.py test` passed all 41 tests.
- `npm run build` succeeded. Tailwind and esbuild generated assets in `static/dist/`.
- `makemigrations --check` found no changes. `check --deploy` passed with production settings.
- Fresh SQLite migration and `seed_demo --reset` succeeded. The seed created 5 directions, 12 departments, 29 demo accounts, 40 events, and 4 periods. Migrations alone created no demo accounts.

Accounts referenced by audit entries can be deactivated. Deletion is blocked to preserve the audit history.

**Remaining:** Phase 2 and 3 features and their demo records are deferred. Live PostgreSQL and SMTP were outside this verification.