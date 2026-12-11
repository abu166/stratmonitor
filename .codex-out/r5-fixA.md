Fixed all seven security findings and all four P1 items.

- User audits record `phone_mobile_changed`. ДСК sees redacted historical values, and event journals omit IP addresses and user agents.
- «Обмен» shows the selected plan’s title and ID and revalidates the selection at commit. Standard import treats deleted and unused codes alike. Archived events retain their original codes.
- Affected writes reload and lock the actor before rechecking access. Profile and import mapping saves reject stale revisions.
- Private-file and export workspace cleanup use directory descriptors on POSIX. Password-link jobs recheck the issuing administrator’s authority. Older queued links without issuer metadata must be reissued.
- Dashboard, Excel, and Word distinguish saved reports from missing obligations. The event list uses the shared overdue rule and falls back to the event deadline when no period applies.

**Verified** — 346 tests passed, `makemigrations --check` found no drift, and the frontend build and production deployment check passed. Three PostgreSQL-only tests were skipped because the sandbox blocked PostgreSQL shared-memory initialization.