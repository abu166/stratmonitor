Read AGENTS.md and docs/SPEC.md first. This is a READ-ONLY security review: do not modify any file.

Review the whole repository (apps/, config/, templates/, frontend/) against SPEC §2 (visibility, edit
rule, status rule) and every one of the 13 requirements of SPEC §7. Look specifically for:
- IDOR: any view/endpoint resolving request ids (events, reports, periods, attachments, messages,
  notifications, personal events, exports, import batches/rows, users) without scoping through
  `Event.objects.visible_to(user)` / owner checks; child ids not bound to their parent.
- Action permission gaps: who can save/submit/return/set status/reopen/override deadlines; staff that is
  not responsible; observers; leadership; admin; closed periods; status only by ДСК with comment rules.
- Visibility leaks in dashboard aggregates, JSON endpoints, chat polling, calendar, notifications bell,
  search/filter dropdowns (e.g. department or user lists revealing other departments' events), exports
  (data built inside the background job), imports (preview/commit touching events the user can't see).
- Uploads/downloads: extension+content checks, path traversal, headers, soft delete rules, versioning.
- XSS (|safe, mark_safe, format_html misuse, json_script, Alpine x-html), mass assignment (forms
  exposing role/department/is_active/state/status fields to wrong users), CSRF (state change on GET,
  csrf_exempt), rate limits (login 5/min email+IP, uploads 30, chat 20, exports 5, imports 5, password
  reset), formula injection in all xlsx outputs, ZIP slip/name sanitising/size cap, personal-event
  isolation (including notifications/reminders/calendar), secrets in repo, DEBUG/SECRET_KEY defaults,
  security headers/CSP, session settings, audit log coverage of SPEC §7.11 and its immutability,
  the job queue (payload trust, re-running jobs as another user), seed_demo running in production.

Only report VERIFIED findings: for each give severity (high/medium/low), file:line, the exact failing
scenario (who does what request and what they get), and the fix. Do not report style issues.
Write the report to stdout as your final reply (<=80 lines). If nothing is found in an area, say so
in one line.
