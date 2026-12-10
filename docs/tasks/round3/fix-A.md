Read AGENTS.md and docs/SPEC.md first and follow them strictly. Do not git commit/push. Do not launch a browser. At the end reply in <=40 lines: status, files changed, test summary, npm run build result, anything not done.

TASK — Round 3, fix run A: security findings + PostgreSQL-trustworthy test suite.
Evidence: `.codex-out/r3-security.md` (findings 1–9) and `.codex-out/r3-tests.md` section "P0".
Every fix gets a regression test that fails before it.

Security (r3-security.md):
1. Status-only import rows must not write any plan field/assignee; run the review transition first and
   reject rows that combine plan changes with review-only status changes (Russian preview error).
2. XLSX reader: before iterating, validate sheet dimensions (max row / max column from the sheet XML /
   dimension and actual cell coordinates), merge spans and total logical cells against config limits;
   use read-only mode where possible; reject with a Russian error. Same budget for preview generation.
3. Login/rate limiting: independent per-IP limit checked before per-email buckets; rate-limit storage
   must not lose live counters under key flooding (e.g. use the database cache table or a dedicated DB
   model with expiry instead of the culling file cache; keep it portable SQLite/PostgreSQL); keep the
   shared-across-processes guarantee.
4. Credential version: add a persistent `credential_version` (or similar) on User, incremented on
   deactivation, role change, admin password reset and explicit "Завершить все сеансы"; bind sessions
   (store in session, check in EnsureUserIsActive) and password-reset tokens to it. Add the admin action
   «Завершить все сеансы» (audited). Guard against deactivating/demoting the last active admin.
5. User deletion: protect personal events (and other owned data) — deletion is refused when the user owns
   personal events or any history; offer deactivation instead (Russian message).
6. Password-set URLs: Django already redirects to a token-free URL; additionally document nginx
   `access_log` redaction for `/accounts/set-password/` in README (the deploy config comes in run B).
7. Period edits: notify only users with open obligations in that period; never for closed periods.
8. Export recovery: persist an attempt-specific output path before generation and reconcile/delete
   orphans during recovery.
9. Password-link: insert the mail job inside the same transaction as the audit row (eager mode runs
   on commit).

PostgreSQL test suite (r3-tests.md P0):
10. Settings: when running tests, use PostgreSQL if `TEST_DB=postgres` (reading POSTGRES_* env vars,
    POSTGRES_HOST may be a unix-socket directory), otherwise SQLite. Document in README/AGENTS:
    `TEST_DB=postgres POSTGRES_DB=... .venv/bin/python manage.py test`.
11. Fix the tests that break on PostgreSQL: worker/command integration tests that close connections
    (move to TransactionTestCase with real commits, assert connection still usable), smoke test manually
    closing responses (let the client manage them; consume streaming content), enum-constraint test
    values within column length + assert the specific constraint name, seed_demo `--reset` allowed on
    PostgreSQL when DEBUG=True (local dev) and refused otherwise — test both. Do not rely on SQLite-only
    behaviour anywhere (ordering without ORDER BY, case sensitivity, string length).
You cannot reach a PostgreSQL server from the sandbox; write the code so it works, the coordinator will
run the suite on PostgreSQL afterwards.

Finish: `.venv/bin/python manage.py test` green on SQLite, `npm run build` OK, `makemigrations --check`
clean, `migrate` + `seed_demo --reset` working on a fresh SQLite DB.
