**Phase 2 complete.** Reports, private versioned attachments, ДСК review, event chat, notifications, the calendar, and contacts are implemented.

**Files changed**

- `apps/reports/`, `apps/plan/`, and `apps/chat/` now support the report workflow, review queue, event card, and authorized chat polling.
- `apps/notifications/`, `apps/accounts/`, `apps/calendar_app/`, and `apps/contacts/` cover queued mail, the notification bell, mail preferences, personal events and reminders, and the directory. Contacts still opens on «Важные номера».
- Updated templates, frontend assets, migrations, security tests, and `seed_demo`.

**Verification**

- All **67 Django tests passed**, including authorization, file validation, workflow transitions, email delivery, and reminder idempotency.
- `npm run build`, `makemigrations --check`, and `check --deploy` with production settings passed.
- `migrate` and `seed_demo --reset` passed on isolated SQLite. The seed produced 40 reports, 5 private PDFs, 68 messages, 3 personal events, and 126 notifications.

**Remaining** — No Phase 2 implementation work. Production cron configuration belongs to Phase 3.