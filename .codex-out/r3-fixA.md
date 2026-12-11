**Status:** Round 3 fix A is complete. Regression coverage includes review-only imports, XLSX limits, shared login throttling, credential revocation, protected account deletion, period notifications, export recovery, and atomic password-link queuing.

**Files changed:** Application code and tests under `apps/`, six Django migrations, `config/settings.py`, `.env.example`, and the admin user template. [README.md](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/README.md) and [AGENTS.md](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/AGENTS.md) document PostgreSQL test setup. The README also documents nginx log protection and the need to sign in again after the credential migration.

**Verification**

- Django suite on SQLite: **197 passed**.
- `npm run build`: passed.
- `makemigrations --check`: no changes detected.
- `migrate` and `seed_demo --reset`: passed on a fresh, isolated SQLite database.
- `check --deploy`: passed with production settings.

**Pending:** The coordinator still needs to run the suite against live PostgreSQL. nginx deployment configuration remains in run B. No commit, push, deployment, or browser launch occurred.