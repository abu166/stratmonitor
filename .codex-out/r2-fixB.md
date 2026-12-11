Round 2, run B is complete. All 158 Django tests passed in **13.4 seconds** including database setup. `npm run build` passed.

**Files changed**

- `apps/imports/` and `templates/imports/` now handle Excel percentages, merged cells, status variants, and non-empty row limits. Column mapping is saved before preview generation. Unknown statuses are flagged, and confirmed status-only rows use ДСК review without editing report values or executor comments.
- `apps/exports/` and `templates/exports/` now record disambiguated ZIP paths in the evidence sheet, check availability in batches, and offer audited, owner-only regeneration with saved filters.
- `apps/plan/`, `apps/reports/`, `apps/chat/`, `apps/contacts/`, and `apps/notifications/` now use bounded page queries, reuse event permissions, and load digest entries only when needed. All `views.py` files are at most 120 lines.
- `apps/analytics/` adds «Год плана» to the dashboard and its drill-down links. `apps/core/` adds deterministic demo examples, Russian evidence captions, and faster test setup.

`makemigrations --check` found no changes. The production settings passed `check --deploy`. On a fresh temporary SQLite database, `migrate` and `seed_demo --reset` produced 40 reports covering every workflow state and execution status, plus five evidence files and 68 chat messages.

No requested work remains. No commits, pushes, or browser sessions were made.