Read AGENTS.md and docs/SPEC.md first and follow them strictly. Do not git commit/push. Do not launch a browser. At the end reply in <=40 lines: status, files changed, test summary, npm run build result, anything not done.

TASK — Round 2, fix run A: core correctness. Three read-only reviews are in `.codex-out/r2-spec.md`,
`.codex-out/r2-ux.md`, `.codex-out/r2-logic.md` — read them for the evidence and scenarios. Fix the items
below, each with a regression test that would fail before the fix. Keep migrations portable.

1. Obligations model. Introduce ONE service (e.g. `apps/reports/obligations.py`) that yields the
   outstanding event×period obligations for a user / for all: visible events assigned to an executor, for
   every period that is not closed (and whose submission window applies), INCLUDING pairs with no
   EventReport row yet; state-based outstanding = report missing or in draft/returned (not submitted /
   accepted). Effective deadline = override ?? period deadline. Use it for: deadline ladder (r2-logic 6,
   r2-spec "Reminders before the first draft"; create the report row only if needed for dedupe),
   dashboard overdue KPI + «Горящие сроки» (consistent with each other, r2-spec "Overdue counts",
   r2-logic 7, 18), «Мои задачи» across all open periods with per-period links (r2-logic 8, r2-spec
   "My tasks"), calendar report deadlines before the first draft, weekly digest (same eligibility and
   14-day horizon). Events list filters «Просрочено» / «Срок на этой неделе» use the effective report
   deadline for the selected period; plan-deadline filters must be labelled as such.
2. Timeliness: store the effective deadline used at submission (e.g. `submitted_deadline`) and use it
   everywhere (card flag, analytics, Excel/Word) for historical lateness and delay (r2-logic 10).
   Returned/reopened reports keep submitted_at history but count as outstanding by state.
3. Periods: validating period edits against existing deadline overrides (r2-logic 9); when a period's
   submission deadline changes, notify affected editors (DeadlineChanged), skipping overridden reports.
4. Job queue: expiring claims (`locked_until` / heartbeat) + recovery of stuck `running` jobs in
   run_worker, including export status reset/fail (r2-logic 4); persist mail delivery intent together
   with the notification_log dedupe record and re-enqueue missing jobs (r2-logic 3, also fix the
   AttributeError in the failure logger); at delivery recheck the optional-mail preference with the
   mandatory flag carried in the payload (r2-logic 19).
5. Concurrency: double submit from two tabs on SQLite must not 500 — serialize/retry the transaction on
   lock contention and return the normal Russian workflow error (r2-logic 5). Configure SQLite with a
   busy timeout / immediate transactions if needed.
6. Decimal precision: bound target/actual values to what all DBs store exactly (validate max digits,
   e.g. 15 significant digits total) and write Excel values beyond float precision as text (r2-logic 1).
7. Data integrity: block target_type changes (or incompatible target edits) once reports hold actuals
   (r2-logic 11); reject NEW inactive users as assignees/responsible in forms and the write service while
   keeping existing ones displayable (r2-logic 14); assignment write service enforces exactly one lead
   in the full desired set inside the transaction (r2-spec); portable DB CheckConstraints for enum
   columns (role, target_type, state, execution_status nullable, export/job/import statuses, action).
8. Authorization: draft/submit routes call can_edit_report / can_submit_report at the boundary and
   return a Russian 403 for forbidden writes (r2-spec). Status audit always records from/to status,
   comment and reason (r2-spec).
9. Analytics: department rating sorts on unrounded ratios (r2-logic 17); dashboard current-period vs
   explicitly selected period give identical populations (r2-logic 18).
10. Production settings: with DEBUG=False require PostgreSQL unless `ALLOW_SQLITE_IN_PRODUCTION=True`
    is set explicitly; tests asserting secure cookie flags in production settings and the
    password-reset/confirm throttle (r2-spec "Security verification").
11. Indexes from r2-ux "Several range and queue filters lack matching indexes" and the notifications
    `(user, -created_at, -id)` index.
12. Add a smoke test `apps/core/tests/test_smoke_routes.py`: for every demo role, GET every named
    URL pattern that needs no args plus representative detail URLs (event card all tabs, period,
    personal event, export, import batch) and assert no 5xx and the expected 200/403/404 per SPEC.

Finish: `.venv/bin/python manage.py test` green, `npm run build` OK, `makemigrations --check` clean,
`check --deploy` with production env OK, `migrate` + `seed_demo --reset` working on a fresh SQLite DB.
