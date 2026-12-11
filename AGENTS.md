# СтратМонитор project instructions

Use [docs/SPEC.md](docs/SPEC.md) as the source of truth. Implement the tasks in `docs/tasks/` in order. Finish the tests and frontend build for each implementation phase before starting the next.

## Stack and configuration

- Use Python 3.14 through `.venv/bin/python`, Django 5.2 LTS, openpyxl, python-docx, and psycopg 3 as pinned in `requirements.txt`. Use SQLite by default locally and in tests. Use PostgreSQL in production and for tests when `TEST_DB=postgres`. Use portable Django migrations and the ORM.
- Django templates, Alpine.js, Tailwind CSS v4 (`@tailwindcss/cli`), Chart.js, and esbuild are the frontend stack. Add the build scripts to `package.json` to compile `frontend/app.css` and bundle `frontend/app.js` and its chart and feature modules into `static/dist/` with `npm run build`. Serve assets through Django's static-file mechanism. Embed server-supplied data with `json_script`.
- Set `AUTH_USER_MODEL = "accounts.User"`. Use the application screens in `apps/adminpanel/` for end-user administration. `django.contrib.admin` may remain disabled.
- `config/env.py` loads `.env` using the Python standard library. Read environment variables in `config/settings.py` and document public keys and placeholders in `.env.example`. Keep domain settings in `STRATMONITOR`, including `partial_weight = 0.5`, `max_upload_mb = 20`, `allowed_extensions` (SPEC §7.3), `ladder_days = [30, 14, 7, 3, 1, 0]`, `import_max_mb = 10`, `import_max_rows = 5000`, and `zip_max_bytes = 2 * 1024**3`. Keep action quotas, the reporting horizon, and the import queue threshold there. System settings saved by the administrator override the organization name, partial weight, optional-mail default, and per-file evidence limit. `MAX_UPLOAD_MB` caps the evidence override, and an explicit profile mail preference wins over the system default.
- Use `LANGUAGE_CODE = "ru"`, `TIME_ZONE = "Asia/Almaty"`, and `USE_TZ = True`. Display local dates as `d.m.Y`. Translate all user-facing text with `gettext`/`gettext_lazy` or `{% translate %}`. Use Django's Russian translations for standard validation and translate custom messages.

## Architecture

```text
config/                          settings.py, env.py, urls.py, wsgi.py, asgi.py
apps/core/                       Base layout support, shared utilities
  enums.py                       Role, TargetType, ExecutionStatus, ReportState, other choices
  authz.py                       authorize, role_required, RoleRequiredMixin
  middleware.py                  EnsureUserIsActive, SecurityHeadersMiddleware
  ratelimit.py                   Shared database-backed per-action limits
  jobs.py                        Job model, queue and dispatch helpers
  management/commands/           run_worker
  templatetags/ui.py             Shared UI inclusion tags
  tests/factories.py             Simple test-data helpers
  tests/security/                IDOR, roles, files, personal events, headers
apps/accounts/                   Custom User, Department, login/logout, set-password, profile
apps/plan/                       StrategicPlan, Direction, Event, EventAssignee, EventObserver
  visibility.py                  EventQuerySet.visible_to(user)
apps/reports/                    ReportingPeriod, EventReport, ReportStatusHistory, Attachment, review queue
  workflow.py                    ReportWorkflow (get or create, save, submit, return, assign status, reopen)
  deadlines.py                   DeadlineResolver
  files.py                       AttachmentStorage (validate, store, version, stream) and signature checks
apps/chat/                       EventMessage, event chat
apps/calendar_app/               PersonalEvent, calendar
apps/contacts/                   ImportantContact, contacts page
apps/notifications/              Notification, NotificationLog, DeadlineLadder, DigestBuilder
  services.py                    notify(users, kind, event, text, mail=bool, mandatory=bool)
  management/commands/           deadline_reminders, personal_reminders, weekly_digest
apps/analytics/                  ProgressCalculator, ExecutionIndex, Timeliness, DashboardQuery, dashboard
apps/exports/                    Export, GenerateExportJob, ExcelReportBuilder, WordReportBuilder,
                                 EvidenceZipBuilder, SafeCell
apps/imports/                    ImportBatch, ImportRow, SpreadsheetTableReader, WordTableReader,
                                 ImportMapper, ImportPreview, ImportCommitter
apps/audit/                      Append-only AuditLog, AuditLogger
apps/adminpanel/                 Users, departments, periods, important contacts, audit viewer
apps/<app>/tests/                Django test packages with test_*.py
apps/<app>/                      App-local models, migrations, urls, views, forms, and permissions
                                 as needed for the app's responsibilities
templates/                       layouts/, components/, dashboard/, events/, reports/, review/,
                                 calendar/, contacts/, chat/, exports/, imports/, admin/, notifications/
frontend/                        app.css, app.js, charts/dashboard.js, modules/*.js
static/dist/                     Built frontend assets
storage/private/                 Authorized private files only
```

- Keep views thin, around 120 lines or less. Keep workflows, calculations, validation, file operations, and data shaping in app services and forms so they can be unit-tested. Keep business logic out of templates.
- Define model/action permissions in one `permissions.py` per app, using plain functions or classes such as `can_view_event`, `can_edit_report`, and `can_set_status`. Call `authorize(user, perm, obj)` from `apps/core/authz.py` at the action boundary. Lookup outside the user's visibility returns `Http404`. A forbidden action on a visible object raises `PermissionDenied` (403). Guard role-specific routes with `@role_required("dsk", "admin")` or `RoleRequiredMixin` as appropriate. `is_superuser` grants no app permissions. The route role guard runs before object or owner lookup. After role access is granted, an out-of-scope ID returns 404.
- Always resolve request-supplied event IDs through `get_object_or_404(Event.objects.visible_to(user), pk=...)` or an equivalent scoped lookup, including child IDs through their event. Reuse `apps/plan/visibility.py` for every event list, search, dashboard, calendar, chat, file, export, and JSON query. Personal events and exports also require owner checks.
- Per write action, use a dedicated `Form` or `ModelForm` with explicit field allowlists, Russian inline validation, and authorization at the view boundary. Wrap multi-row changes such as report transitions and import commits in `transaction.atomic()` and enqueue dependent work after commit.
- Use `models.TextChoices` or `models.IntegerChoices` in `apps/core/enums.py` for Russian labels and a Tailwind `color` helper. Templates use helpers for enum and role checks. Put reusable template partials under `templates/components/` with inclusion tags in `apps/core/templatetags/ui.py` (`status_badge`, `direction_badge`, `deadline_badge`, `kpi_tile`, `filter_bar`, `empty_state`, `card`).
- Configure Django DB sessions with `SESSION_COOKIE_HTTPONLY=True` and `SESSION_COOKIE_SAMESITE="Lax"`. Use Django login session rotation and update `last_login_at`. Register `EnsureUserIsActive` and `SecurityHeadersMiddleware` globally for web requests. Use `AUTH_PASSWORD_VALIDATORS` for ten characters minimum plus letters and digits. Bind sessions and set-password links to the user's credential version. Count failed logins with database-backed counters. Allow five failures per minute per email/IP pair and apply a separate IP ceiling of `LOGIN_IP_FAILURE_LIMIT` failures per minute (default 100). Use `@rate_limit(...)` in `apps/core/ratelimit.py` for the §7.8 limits and return Russian HTTP 429 responses. Use shared DB buckets for action quotas and for the per-event, per-recipient chat notification cap.
- Set `STORAGE_PRIVATE_ROOT = BASE_DIR / "storage" / "private"`. Keep files outside public static and media paths and use authorized `FileResponse(as_attachment=True)` downloads with sanitized filenames and `nosniff`. Use the standard-library signature checks in `apps/reports/files.py` for matching content and extension, including rejection of macro-enabled files, per SPEC §7.3. Normalize and UTF-8 byte-limit ZIP name components, and disambiguate collisions with IDs as described in SPEC §7.10.
- Queue exports and Django mail via the DB `Job` model in `apps/core/jobs.py` (`name`, `payload`, `status`, `attempts`, `error`, `run_after`) and `run_worker`. Use `JOBS_EAGER=True` in tests. Use `notify` for database notifications and queued mail. Run `deadline_reminders` daily at 09:00, `personal_reminders` every five minutes, and `weekly_digest` Mondays at 08:30, in Asia/Almaty. Document cron and, if implemented, the optional `run_scheduler` command.
- Test each new route and every security requirement in SPEC §7. Use the Django test runner with `test_*.py` in app test packages and the shared security test package. Use helper functions from `apps/core/tests/factories.py` for all domain models. Use Django's test helpers without pytest or factory_boy.
- `seed_demo` only runs with `DEBUG=True` or explicit `--force`, prints the demo logins with password `Password123`, and supports `--reset`. Normal migrations never create demo users.
  PostgreSQL demo resets require `DEBUG=True`.
- In the phase 3 README, document the production configuration in SPEC §7.12, including `DEBUG=False`, HTTPS, secure session/CSRF cookies, production HTTPS HSTS, PostgreSQL, Gunicorn installed on the server, nginx serving static files only, the systemd worker and cron, daily DB and private storage backups, and hosting in Kazakhstan.

## Commands

Run the tests and build at the end of each implementation task. With the production environment file and a writable private-storage root at mode `0700`, verify `deploy/bin/manage check --deploy` as shown in the README. Run the demo reset only against the intended local SQLite database.

```sh
.venv/bin/python manage.py test
TEST_DB=postgres POSTGRES_DB=stratmonitor_dev .venv/bin/python manage.py test
npm run build
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check
.venv/bin/python manage.py migrate && .venv/bin/python manage.py seed_demo --reset
```

## Do not

- Do not commit, push, deploy, or run a browser during phase tasks.
- Do not edit `.env` secrets, commit real secrets, expose private storage, or weaken tests to make them pass.
- Do not add or install Python or npm dependencies in the sandbox. Do not use raw SQL or a second event-visibility implementation.
- Do not use CDN assets, inline JavaScript logic, template comparisons against raw role/status strings, or Django's built-in admin for end users.
