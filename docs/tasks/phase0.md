TASK — Phase 0: write the project documents (NO application code yet).

The source brief is docs/reference/STRATMONITOR_SUPER_PROMPT.md. It was written for Laravel/PHP. The owner
changed the stack: we build it in **Python + Django** instead. Your job is to port the brief to Django,
keeping every functional and security requirement, and to write:

1. `docs/SPEC.md` — §A of the brief, adapted to Django. Keep all domain rules, roles, visibility rule,
   edit rule, status rule, data model (as Django models/fields; same tables & constraints), calculations,
   screens, notifications, ALL 13 security requirements, demo data. Replace Laravel terms with the Django
   equivalents below. Keep it the single source of truth; be precise and complete (do not shorten rules).
2. `AGENTS.md` — §B of the brief, adapted: Django project layout, rules, commands, "do not" list.
3. `docs/tasks/phase1.md`, `phase2.md`, `phase3.md`, `phase4.md` — §C phase tasks adapted to Django,
   same scope and same test lists, each starting with the standard prefix:
   "Read AGENTS.md and docs/SPEC.md first and follow them strictly. Do not git commit/push. Do not launch a
   browser. At the end reply in <=40 lines: status, files changed, test summary, npm run build result,
   anything not done."

Stack decisions (already made, installed, fixed — write them into SPEC/AGENTS):
- Python 3.14 in `.venv/` (use `.venv/bin/python`), Django 5.2 LTS, openpyxl, python-docx, psycopg 3
  (prod PostgreSQL). See requirements.txt. NO other Python packages may be added (sandbox has no network).
- Frontend: Django templates + Alpine.js + Tailwind CSS v4 (`@tailwindcss/cli`) + Chart.js, JS bundled with
  esbuild. Sources in `frontend/` (`frontend/app.css`, `frontend/app.js`, `frontend/charts/dashboard.js`,
  `frontend/modules/*.js`), output to `static/dist/` via `npm run build` (add the scripts to package.json).
  No CDN, no inline <script> with logic; pass data to JS with Django's `json_script` filter.
- Project package `config/` (settings, urls, wsgi, asgi). Apps under `apps/`:
  `core` (enums, middleware, rate limiting, template tags/components, base layout, utils),
  `accounts` (custom User model `AUTH_USER_MODEL = "accounts.User"`, Department, roles, login/logout,
  set-password, profile), `plan` (StrategicPlan, Direction, Event, EventAssignee, EventObserver, visibility),
  `reports` (ReportingPeriod, EventReport, ReportStatusHistory, Attachment, workflow, deadline resolver,
  attachment storage, review queue), `chat` (EventMessage), `calendar_app` (PersonalEvent, calendar),
  `contacts` (ImportantContact, contacts page), `notifications` (Notification model = "database channel",
  NotificationLog, notify service, reminders, digest), `analytics` (calculators, DashboardQuery, dashboard),
  `exports` (Export, builders, SafeCell), `imports` (ImportBatch, ImportRow, readers, mapper, preview,
  committer), `audit` (AuditLog append-only, AuditLogger), `adminpanel` (admin area screens: users,
  departments, periods, important contacts, audit viewer). Do NOT use django.contrib.admin for end users
  (it may be left disabled entirely).
- Laravel → Django mapping to use in the docs:
  - Enums → `models.TextChoices`/`IntegerChoices` in `apps/core/enums.py` with Russian labels and a
    `color` helper (Tailwind classes); templates never compare raw strings (use helper properties).
  - `Event::scopeVisibleTo` → `EventQuerySet.visible_to(user)` (custom manager) implemented once in
    `apps/plan/visibility.py`; every list/search/dashboard/calendar/chat/file/export/JSON view uses it.
  - Policies → one `permissions.py` per app with plain functions/classes (`can_view_event(user, event)`,
    `can_edit_report`, `can_set_status`, …) and a single helper `authorize(user, perm, obj)` in
    `apps/core/authz.py` that raises `PermissionDenied` (403) — or `Http404` when the object is outside
    the user's visibility (do not leak existence). Objects from request ids are always fetched through
    `visible_to(user)` (`get_object_or_404(Event.objects.visible_to(user), pk=...)`). No superuser bypass:
    `is_superuser` grants nothing in app permissions.
  - Role middleware → decorator `@role_required("dsk", "admin")` / mixin `RoleRequiredMixin` in
    `apps/core/authz.py`.
  - FormRequest → Django `Form`/`ModelForm` per write action (validation in Russian).
  - Blade components → template partials under `templates/components/` + inclusion tags in
    `apps/core/templatetags/ui.py`: `status_badge`, `direction_badge`, `deadline_badge`, `kpi_tile`,
    `filter_bar`, `empty_state`, `card`.
  - `__()` → `gettext`/`{% translate %}`; `LANGUAGE_CODE = "ru"`, `TIME_ZONE = "Asia/Almaty"`, `USE_TZ = True`,
    dates displayed `d.m.Y`. Django's built-in Russian translations cover validation messages.
  - Laravel notifications → `apps/notifications/services.py::notify(users, kind, event, text, mail=bool,
    mandatory=bool)` writing `Notification` rows and sending mail (Django email) through the job queue.
  - Queue → own lightweight DB-backed queue: `apps/core/jobs.py` with a `Job` model (name, payload json,
    status queued|running|done|failed, attempts, error, run_after) + `manage.py run_worker`; setting
    `JOBS_EAGER` (True in tests) runs jobs immediately. Exports and mail go through it.
  - Scheduler → management commands `deadline_reminders` (daily 09:00 Asia/Almaty), `personal_reminders`
    (every 5 min), `weekly_digest` (Mon 08:30); README gives crontab lines; optional `run_scheduler`
    command that loops and fires them at the right times (for environments without cron).
  - Login throttling → cache-based, 5 attempts/min per email+IP; rate limits (uploads 30/min, chat 20/min,
    exports 5/min, imports 5/min, password reset 5/min) → decorator `@rate_limit("uploads", 30, 60)` in
    `apps/core/ratelimit.py` returning 429 with a Russian message.
  - Password rules → `AUTH_PASSWORD_VALIDATORS`: min length 10 + custom validator requiring letters and
    digits. Users get a "set password" link via Django's `PasswordResetTokenGenerator` flow.
  - Session: `cycle_key` on login (Django default), `last_login_at`, `EnsureUserIsActive` middleware logs
    out deactivated users on next request.
  - Files: private storage root `STORAGE_PRIVATE_ROOT = BASE_DIR / "storage" / "private"` (outside
    STATIC/MEDIA, never served by URL); path `attachments/{report_id}/{uuid}.{ext}`. MIME by content via
    our own signature sniffing in `apps/reports/files.py` (no python-magic): PDF `%PDF-`, PNG, JPEG,
    OLE2 CFB for .doc/.xls, ZIP + `[Content_Types].xml` with `word/` resp. `xl/` parts for .docx/.xlsx;
    reject macro-enabled (`vbaProject.bin`) and anything mismatched. Downloads via `FileResponse(as_attachment=True)`
    + `X-Content-Type-Options: nosniff`, sanitised filename.
  - Security headers middleware `apps/core/middleware.py::SecurityHeadersMiddleware` (CSP per brief §7.7;
    `'unsafe-eval'` for standard Alpine build; no Vite origin needed), plus Django settings
    (`SECURE_*`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, HSTS only when `DEBUG=False` and HTTPS).
    "SESSION_ENCRYPT" → use `signed_cookies`? NO — use DB sessions, `SESSION_COOKIE_HTTPONLY`, `SameSite=Lax`.
  - Config: settings read env vars (tiny `.env` loader in `config/env.py`, no python-dotenv), `.env.example`.
    `config/settings.py` holds `STRATMONITOR = {partial_weight 0.5, max_upload_mb 20, allowed_extensions,
    ladder_days [30,14,7,3,1,0], import_max_mb 10, import_max_rows 5000, zip_max_bytes 2 GiB, ...}`.
  - Migrations: Django migrations, portable (SQLite locally/tests, PostgreSQL prod), no raw SQL.
  - Demo data: `manage.py seed_demo` (refuses unless `DEBUG=True` or `--force`), users with password
    `Password123` printed by the command; demo emails `dsk@stratmonitor.test`, `admin@…`, `rector@…`,
    `leader@…`, `head.science@…`, `staff.science@…` etc. Fresh demo DB command:
    `.venv/bin/python manage.py migrate && .venv/bin/python manage.py seed_demo --reset`.
  - Tests: Django test runner `.venv/bin/python manage.py test` (no pytest); layout `apps/<app>/tests/`
    with `test_*.py`, security tests in `apps/core/tests/security/` (or `tests/security/` package)
    covering IDOR, roles, files, personal events, headers. Factories: simple helper functions in
    `apps/core/tests/factories.py` (no factory_boy).
  - Commands block for AGENTS.md: tests `.venv/bin/python manage.py test`, build `npm run build`,
    checks `.venv/bin/python manage.py check --deploy` (with prod env) and `makemigrations --check`.
- Production notes (README in phase 3): gunicorn is NOT installed — document `pip install gunicorn` on the
  server, nginx serving `static/` only (never `storage/`), `DEBUG=False`, secure cookies, HTTPS, worker
  (`manage.py run_worker` under systemd), cron for the commands, daily DB + storage backups, hosting in
  Kazakhstan (Закон РК «О персональных данных и их защите»).

Rules for this phase: only write the four docs files listed above (plus docs/tasks/*.md). Do not create
application code, do not run pip/npm installs. Keep documents in English except Russian UI strings/labels.
Reply in <=25 lines: files written and any requirement you could not map.
