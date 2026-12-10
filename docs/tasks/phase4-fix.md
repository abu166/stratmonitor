Read AGENTS.md and docs/SPEC.md first and follow them strictly. Do not git commit/push. Do not launch a browser. At the end reply in <=40 lines: status, files changed, test summary, npm run build result, anything not done.

TASK — Phase 4 fix run. A read-only security review produced the findings in `.codex-out/phase4-review.md`.
Fix them, each with a regression test that fails before the fix:

1. Settings (highest priority): DEBUG must be opt-in (default False); when DEBUG is False refuse to start
   with a missing/development/placeholder SECRET_KEY (the one in .env.example or any "django-insecure"/
   "change-me" style value) with a clear ImproperlyConfigured message. Keep tests and local dev working
   (local .env / test settings may set DEBUG=True and a dev key explicitly). Update .env.example + README.
2. Import commit must not change actual values/comments of reports that are `submitted` or `accepted`
   (only draft/returned, open period) — such rows become errors/skip in the preview with a Russian
   message; statuses only through ReportWorkflow.set_status when the checkbox is ticked.
3. Saved import previews: re-check visibility when rendering; do not show values derived from events
   no longer visible; for codes matching deleted/invisible events show a generic «Код недоступен» error.
4. Weekly digest notifications: store source event ids and filter entries by current visibility when
   rendering in the bell/notification list.
5. Queued mail: enqueue recipient user id + source ids only; at send time resolve the current email,
   skip inactive users, recheck event visibility / personal-event ownership.
6. Import mapping GET (sheet/table parsing) must count against the imports rate budget (5/min).
7. DOCX table reader: bound row width, gridSpan/vMerge spans and total logical cells (config limits)
   before materialising the table; reject with a Russian error.
8. Admin user deletion: block when the user is referenced as responsible on any assignment (or any
   other plan reference) — require reassignment; Russian error message.
9. Audit successful password set/reset redemption (`password_set`, with ip + user agent).
10. Exports: deny download when the export has no recorded source scope (treat as must-regenerate).
Skip the finding about incomplete OOXML packages (not a security issue).

Finish: `.venv/bin/python manage.py test` green, `npm run build` OK, `makemigrations --check` clean,
`check --deploy` with production env OK, `migrate` + `seed_demo --reset` still working locally.
