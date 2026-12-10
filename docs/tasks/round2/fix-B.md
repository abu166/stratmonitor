Read AGENTS.md and docs/SPEC.md first and follow them strictly. Do not git commit/push. Do not launch a browser. At the end reply in <=40 lines: status, files changed, test summary, npm run build result, anything not done.

TASK — Round 2, fix run B: imports, exports, performance, demo data. Evidence and scenarios are in
`.codex-out/r2-spec.md`, `.codex-out/r2-ux.md`, `.codex-out/r2-logic.md` (run A already fixed core
correctness — read the current code first). Each fix gets a regression test that would fail before it.

Imports
1. Percent values: read Excel number formats (125% cell → 125 when the mapped unit is %), parse text
   suffixes «125,50 %», «12,5 ‰», spaces / NBSP thousands, comma decimals (r2-logic 2).
2. Merged cells: Word — count distinct grid cells for header detection and keep leading/trailing grid
   offsets when extracting rows (r2-spec "Word column mapping", r2-logic 12); Excel — carry values down
   inside explicit merge ranges (r2-logic 12).
3. Status normalisation: case, ё/е, en/em dash, «неисполнено», «не выполнено», «выполнено», «частично»,
   «+», «−», «-», «в работе», «в процессе»; unrecognised status text is flagged in the preview next to
   the «Применить статусы из файла» checkbox and never silently dropped (r2-logic 13, r2-spec).
4. Status-only rows for submitted/accepted reports: allowed through the ДСК review transition
   (ReportWorkflow.set_status, comment «Импорт», change reason when status changes) when the checkbox is
   ticked; actuals/comments of submitted/accepted reports remain protected (r2-spec).
5. The 5 000-row limit counts non-empty data rows; header scan bounded separately (r2-logic 15).
6. Batch states `mapped` and `failed` are persisted and shown (r2-spec); mapping reads use a separate
   rate-limit bucket from commit so switching tables cannot 429 the commit (r2-ux).
Exports
7. ZIP folder names disambiguated by event identity when sanitised names collide; resulting paths recorded
   in the evidence sheet (r2-logic 16). Keep sanitising (do not fail the export).
8. Export list: batch-check availability per export on the page; unavailable ones show
   «Сформируйте выгрузку заново» with a «Сформировать заново» POST action reusing saved filters
   (rate-limited, audited, owner-only) (r2-spec, r2-ux).
Performance (r2-ux "Performance and code health")
9. Event card: reuse per-event capabilities instead of repeating visibility checks per assignment /
   evidence group; select_related submitted_by etc.; add assertNumQueries tests that stay constant as
   assignments/evidence grow. Bell: prefetch digest entries only when needed.
10. Chat cursor paging (latest N + «Показать ранее»), «Мои задачи» pagination per group, contacts search
    pushed into the DB (Cyrillic case-insensitive, normalised phone digits) before pagination.
11. Move the save/upload/submit orchestration out of apps/reports/views.py into a service; keep views
    ≤ ~120 lines everywhere (check all views files).
Demo data
12. seed_demo uses a fixed demo clock so every workflow state/status, evidence and chat example exists
    regardless of the run date, while no timestamp is in the future relative to now; Russian evidence
    captions (r2-spec §8).
Dashboard
13. Implement the «Год плана» filter (strategic plan year range) separate from «Целевой год», carried
    through chart drill-down URLs (r2-spec).

Finish: `.venv/bin/python manage.py test` green, `npm run build` OK, `makemigrations --check` clean,
`migrate` + `seed_demo --reset` working on a fresh SQLite DB.

Test speed
14. The suite now takes ~90 s (was 7 s). Use a fast password hasher (MD5PasswordHasher) only when running
    tests, share expensive fixtures via setUpTestData, and keep subprocess-based settings tests minimal.
    Target: full suite under ~30 s on this machine without weakening any assertion.
