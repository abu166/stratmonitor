Read AGENTS.md and docs/SPEC.md first. READ-ONLY review: do not modify any file. You may run the test
suite and read-only shell commands (e.g. .venv/bin/python manage.py shell with assertNumQueries-style
CaptureQueriesContext against a temp test DB) but never write files in the repo.
Goal: QUALITY REVIEW of UX, accessibility, performance and code health.
1. UX/UI (templates/, frontend/): confusing flows, missing empty states, missing confirmations for
   destructive actions (delete event/file/personal event, close period), missing success/error flashes,
   forms without inline Russian errors, inconsistent badges/colours vs SPEC §5 palette, pagination/sort
   gaps, mobile (375px) overflow risks, charts without legends/tooltips, navigation dead ends.
2. Accessibility: labels for inputs, button types, aria for the bell dropdown/off-canvas sidebar/tabs,
   focus states, colour contrast of badges, keyboard access to Alpine dropdowns, lang="ru".
3. Performance: N+1 queries on events list, event card, my tasks, review queue, dashboard, calendar,
   contacts, exports, notifications bell (rendered on every page!). Estimate query counts per page for
   the demo dataset and name the missing select_related/prefetch/annotate. Missing DB indexes for common
   filters (deadline, state, execution_status, reporting_period, assignable lookups, notifications unread).
4. Code health vs AGENTS.md rules: views over ~120 lines, business logic in views/templates, duplicated
   visibility logic, raw string comparisons of enums in templates, dead code, missing tests for routes.
Report only concrete, verified issues with file:line and the fix. Order by impact. Final reply <=90 lines.
