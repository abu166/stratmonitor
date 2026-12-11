Implemented round-five items 5–17. Split the hotspots, shared reporting and export rules, centralized policy settings, removed dead helpers, and reduced fixture setup while preserving coverage.

Updated SPEC, README, and AGENTS to reflect current behavior. Added the [large-database migration guide](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/README.md:216) and [SQLite and PostgreSQL 17 CI jobs](/Users/abukhassymkhydyrbayev/Documents/GitHub/stratmonitor/.github/workflows/ci.yml).

- SQLite finished green with 367 tests and 3 skips.
- `makemigrations --check`, `npm run build`, and the production deployment check passed.
- Ruff was unavailable in `.venv`, so I addressed the AST review findings. The sandbox blocked PostgreSQL shared-memory initialization, leaving the PostgreSQL suite unverified locally.