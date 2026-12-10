# SUPER PROMPT — build «СтратМонитор» (university Strategic Plan monitoring CRM)

You are the lead engineer and orchestrator for a NEW, standalone project. Build a complete, working,
secure web application end to end. Work in a NEW folder (e.g. `~/Documents/GitHub/stratmonitor`) with its
own git repo — never inside any other existing project.

## How to work
- Use **Codex CLI** for the bulk of code writing (my Claude weekly limit is almost used up). Claude role:
  orchestration, writing specs for each phase, reviewing diffs for logic and security, running tests,
  and the final check in the in-app browser. Typical call:
  `codex exec -C <project> -s workspace-write -m gpt-6.2-sol -c model_reasoning_effort="high" -o <out.md> "<task>" </dev/null`
  (run it in the background; Codex sandbox has no network, so install all composer/npm packages yourself first).
- Before writing code, put §A (SPEC) into `docs/SPEC.md` and §B (architecture rules) into `AGENTS.md`
  of the new repo — Codex reads AGENTS.md automatically.
- Build in the three phases of §C, one Codex run each, sequentially (they touch the same files).
  After each phase: read the report, review key files yourself (policies, visibility scope, file
  download, status setting), run `php artisan test` and `npm run build`, fix or send Codex back with
  concrete findings. Do not move on with red tests.
- Then phase 4: a read-only Codex security review (`-s read-only`) against SPEC §7 → fixes → re-test.
- Finally: start the app (`php artisan serve` via a launch config), log in with each demo role in the
  in-app browser and click through every screen; screenshot the dashboard, the event card, the review
  panel. Check that department A cannot open department B's event by URL.
- Do not commit with any co-author lines; do not push or deploy unless I explicitly say so.
- Answer me in Russian; code and commits in English.

## Context
The Департамент стратегии и качества корпоративного управления (ДСК) monitors the university's
Strategic Development Plan: 5 directions, each with мероприятия; executors are departments (one or
several) or officials (ректор, проректор); targets are a sum, a % or done/not done by a given year;
two reports per year (January–September and October–December); 4 statuses ИСПОЛНЕНО / ЧАСТИЧНО
ИСПОЛНЕНО / В РАБОТЕ / НЕ ИСПОЛНЕНО set ONLY by ДСК based on evidence files (PDF/Excel/Word) uploaded by
executors; ДСК sets deadlines; dashboards with % done, deadline analytics, department performance,
filters by direction and department; private personal events; observers on tasks; everyone sees only
their own tasks; ДСК exports Excel/Word reports with evidence for any period; contacts tab (staff phones
and emails, department landlines); chat per task; frequent deadline notifications; parser that imports
existing Excel/Word reports.
(If they still exist, `/private/tmp/crm-plan/CRM_Stratplan_plan.pdf` — the concept with screen mockups —
and `/private/tmp/crm-plan/Форма_заявки_СтратМонитор.xlsx` — the filled digitalisation request with 33
process steps and 28 requirements — are useful references; they are in a tmp folder, copy them if found.)

## Environment
macOS; Homebrew PHP 8.3 (has pdo_sqlite, pdo_pgsql, zip, gd, intl, sodium), Node, Composer, Codex CLI.
Bootstrap (run yourself, needs network):
```
composer create-project laravel/laravel stratmonitor "^12.0"
cd stratmonitor && composer require laravel/breeze --dev && php artisan breeze:install blade
composer require phpoffice/phpspreadsheet phpoffice/phpword
npm install chart.js && npm run build && git init
```

---

# §A — SPEC (put into docs/SPEC.md)

# СтратМонитор — specification (single source of truth)

University CRM for monitoring the Strategic Development Plan («Стратплан»).
Owner of the process: **ДСК** (Департамент стратегии и качества корпоративного управления).
UI language: **Russian** (all user-facing strings in Russian, wrapped in `__()` so kk/en can be added later).

Stack: Laravel 12, PHP 8.3, Blade + Alpine.js + Tailwind (Breeze already installed), Vite, Chart.js,
phpoffice/phpspreadsheet, phpoffice/phpword. DB: SQLite locally/tests, PostgreSQL or MySQL in production
(write portable migrations — no DB-specific SQL).

---

## 1. Domain glossary

| Term (RU) | Code name | Meaning |
|---|---|---|
| Направление | `Direction` | One of 5 strategic directions (number 1–5, title, colour). |
| Мероприятие | `Event` | A plan item with a target, deadline, executors. |
| Исполнитель | `EventAssignee` | Polymorphic: a `Department` **or** a `User` (ректор, проректор = role `official`). One assignee is `is_lead`. A department assignee may have a `responsible_user_id` (staff member of that department). |
| Наблюдатель | `event_observers` | User who can view the event, its report, files, chat; receives notifications; cannot edit. |
| Отчётный период | `ReportingPeriod` | Two per year: `half=1` = 1 January – 30 September, `half=2` = 1 October – 31 December. Has `submission_deadline` (set by ДСК) and `closed_at`. |
| Отчёт | `EventReport` | One per (event, period). Jointly prepared by the event's executors. |
| Подтверждающий документ | `Attachment` | Evidence file attached to a report, versioned. |
| Статус исполнения | `ExecutionStatus` | `done` ИСПОЛНЕНО, `partial` ЧАСТИЧНО ИСПОЛНЕНО, `in_progress` В РАБОТЕ, `not_done` НЕ ИСПОЛНЕНО. **Set only by ДСК.** |
| Состояние отчёта | `ReportState` | Executor-side workflow: `draft` Черновик, `submitted` Отправлен (на проверке), `returned` Возвращён на доработку, `accepted` Принят (status assigned). Separate from ExecutionStatus. |
| Тип цели | `TargetType` | `amount` (sum in тенге, decimal), `percent` (0–100+ or count with unit), `binary` (done/not done, «+/−»). |
| Личное событие | `PersonalEvent` | Private calendar item visible **only to its owner** (not to ДСК, not to admin). |

## 2. Roles (`App\Enums\Role`, column `users.role`)

| Role | RU label | Can |
|---|---|---|
| `admin` | ИТ-администратор | Manage users, departments, important contacts, system settings. Read-only on plan data. Never sees personal events. Cannot set execution statuses. |
| `dsk` | ДСК | Everything on plan data: CRUD directions/events/assignees/observers/periods/deadlines, review reports, return them, set execution statuses, export, import, manage contacts. Sees all events. |
| `leadership` | Руководство | Read-only on all events, reports, files, dashboards; can export; can post in chats. |
| `dept_head` | Руководитель департамента | Sees events assigned to their department (+ events where they are observer/personal assignee). Assigns the responsible staff member. Edits & submits reports of their department's events. |
| `staff` | Сотрудник департамента | Sees events assigned to their department (+ observer/personal). Edits & submits the report only where they are the `responsible_user_id` of their department's assignment. |
| `official` | Должностное лицо (ректор, проректор) | Sees events where they are a personal (User) assignee (+ observer). Edits & submits those reports. |

Observer is not a role — any user can be an observer of a specific event.

### 2.1 Visibility rule (THE central rule — implement once, reuse everywhere)

`Event::scopeVisibleTo(Builder $q, User $user)`:
- `dsk`, `leadership`, `admin` → all events.
- otherwise → events where **any** of:
  - an assignee is the user's department (`assignable_type = Department`, `assignable_id = user.department_id`);
  - an assignee is the user (`assignable_type = User`, `assignable_id = user.id`);
  - the user is an observer.

Every list, search, dashboard aggregate, calendar, chat, file download, export and JSON endpoint MUST go
through this scope or through the policies built on it. Direct `Event::find()` from a request id without the
policy check is a bug. Child records (reports, attachments, messages) inherit visibility from their event.

### 2.2 Edit rule for reports (`EventReportPolicy::update` / `submit`)
Allowed when the report state is `draft` or `returned`, the period is not closed, and:
- `dsk` → always (ДСК may fill in on behalf of executors);
- `official` → user is a User assignee of the event;
- `dept_head` → user's department is an assignee;
- `staff` → user is `responsible_user_id` of their department's assignment.
Observers and leadership never edit. After the deadline passed, executors can still submit (it is
recorded as late) unless the period is closed; ДСК can reopen.

### 2.3 Execution status rule
Only `dsk` can set/change `execution_status` (policy + FormRequest + dedicated route under `role:dsk`
middleware). `partial` and `not_done` require a comment. Every change writes `ReportStatusHistory`
and the audit log. Setting a status moves the report to `accepted`. Changing an existing status requires
a reason.

## 3. Data model (migrations)

- `departments`: id, name, short_name, landline (nullable), room (nullable), email (nullable),
  head_user_id (nullable FK users, nullOnDelete), is_active, timestamps.
- `users` (extend Breeze): role (string, default `staff`), department_id (nullable FK), position,
  phone_mobile, phone_internal, is_active (default true), last_login_at.
  **No public registration** — remove the register routes/views/links; users are created by admin
  and receive a password-reset (set password) email.
- `strategic_plans`: id, title, year_from, year_to, approval_ref (приказ №), approved_at, is_active.
- `directions`: id, strategic_plan_id, number (1–5), title, description, color (hex), unique(plan, number).
- `events`: id, direction_id, code (e.g. «2.4.1», unique per plan via direction), title, description,
  target_type, target_value (decimal 18,2 nullable — null for binary), unit (nullable, e.g. «тг», «%», «чел.»),
  target_year, deadline (date), created_by, timestamps, softDeletes.
- `event_assignees`: id, event_id, assignable_type, assignable_id, is_lead (bool), responsible_user_id
  (nullable), unique(event_id, assignable_type, assignable_id).
- `event_observers`: event_id, user_id, added_by, timestamps, primary(event_id, user_id).
- `reporting_periods`: id, year, half (1|2), starts_on, ends_on, submission_opens_on, submission_deadline,
  closed_at (nullable), unique(year, half).
- `event_reports`: id, event_id, reporting_period_id, state, actual_value (decimal nullable),
  actual_binary (bool nullable), executor_comment (text), deadline_override (date nullable),
  submitted_at, submitted_by, returned_at, return_comment, execution_status (nullable),
  status_comment, status_set_by, status_set_at, timestamps, unique(event_id, reporting_period_id).
- `report_status_histories`: id, event_report_id, from_status, to_status, comment, user_id, created_at.
- `attachments`: id, event_report_id, original_name, disk, path, mime, size, sha256, version (int),
  previous_id (nullable self-FK), uploaded_by, timestamps, softDeletes.
- `event_messages`: id, event_id, user_id (nullable = system message), body (text), timestamps.
- `personal_events`: id, user_id, title, notes, starts_at, ends_at (nullable), remind_at (nullable),
  reminded_at (nullable), timestamps.
- `important_contacts`: id, title, phone, note, sort, timestamps (emergency / important numbers).
- `audit_logs`: id, user_id (nullable), action, subject_type, subject_id, changes (json), ip, user_agent,
  created_at. **Append-only**: no update/delete code paths, model guards against update/delete.
- `notification_logs`: id, user_id, event_report_id, kind, sent_on (date), unique(user_id, event_report_id, kind).
- `exports`: id, user_id, format (xlsx|docx|zip), filters (json), status (queued|running|done|failed),
  path, error, finished_at, timestamps.
- `import_batches`: id, user_id, original_name, path, source_type (xlsx|docx), status
  (uploaded|mapped|previewed|committed|failed), headers (json), mapping (json), summary (json), timestamps.
- `import_rows`: id, import_batch_id, row_number, raw (json), parsed (json), errors (json), action
  (create|update|skip), timestamps.
- Laravel `notifications` table (database channel) + `jobs` (exists).

## 4. Calculations (`App\Services\Analytics\*`, unit-tested)

- **Progress of a report** (`ProgressCalculator`): amount/percent → `min(actual / target, 1)`;
  binary → 1 if `actual_binary` true else 0; null target → null.
- **Execution index** for a set of assessed reports: `(done + w × partial) / assessed`, `w =
  config('stratmonitor.partial_weight', 0.5)`. Also report «fully done %» = done / assessed.
  Reports without a status are counted separately as «не оценено».
- **Timeliness**: on-time = submitted_at ≤ effective deadline (`deadline_override ?? period.submission_deadline`).
  Per department: on-time %, average delay in days of late submissions, overdue count (not submitted & past deadline).
- Department rating: sort by execution index, tie-break by on-time %.
- An event with several department assignees counts for **each** of them in per-department analytics.

## 5. Screens (Russian UI, sidebar layout)

Sidebar: Главная (dashboard) · Мои задачи · Мероприятия · Проверка (dsk) · Календарь · Контакты ·
Отчёты и выгрузка (dsk, leadership) · Импорт (dsk) · Администрирование (admin; dsk sees «Периоды»).
Top bar: notification bell (unread count, dropdown, mark read), user menu.

1. **Dashboard** — KPI tiles (всего мероприятий, исполнено %, индекс исполнения, просрочено, на проверке);
   doughnut by status; stacked bar by direction; horizontal bar department rating; line by period;
   «Горящие сроки» list (next 14 days). Filters: plan year, period, direction, department, status.
   Clicking a chart segment opens the events list with that filter. Data endpoint returns JSON computed
   strictly from `visibleTo`. Non-ДСК users see the same dashboard limited to their events.
2. **Мероприятия** — table with filters (direction, department, executor, status, period, year, overdue,
   «срок на этой неделе», search by code/title), pagination, sort. ДСК: create/edit/delete.
3. **Event card** — header (code, direction badge, title, target, deadline, executors with lead mark,
   observers), tabs: Отчёт (current period) · История периодов · Документы · Чат · Журнал.
   Report form for editors: actual value (or yes/no for binary), comment, file upload (multiple),
   buttons «Сохранить черновик», «Отправить на проверку». ДСК sees review panel: status select + comment,
   «Вернуть на доработку».
4. **Мои задачи** — events where the user is executor/responsible, grouped: Требует действия
   (draft/returned with open period), На проверке, Завершено; with deadline badges.
5. **Проверка (ДСК)** — queue of submitted reports, oldest first, filters; open → review.
6. **Календарь** — month grid: deadlines of visible events/periods + own personal events (create/edit/delete
   own only). List view on mobile.
7. **Контакты** — users (ФИО, должность, департамент, mobile, email, internal), departments
   (landline, room, email, head), important numbers block; search. Admin/ДСК manage important numbers.
8. **Отчёты и выгрузка** — form: date range (any, e.g. 01.01–30.09), direction, department, status;
   formats: Excel, Word, ZIP of evidence (folders `<direction>/<event code>/<file>`). Generated by a queued
   job; list of the user's exports with status and download link.
9. **Импорт** — upload .xlsx/.docx → pick table/sheet and map columns to fields (code, title, direction,
   executors, target, actual, status, comment) → preview with per-row errors (unknown department, duplicate
   code, bad number) → commit. Imported statuses are written as ДСК-assigned only after ДСК confirms on the
   preview (checkbox), and are recorded in history with comment «Импорт».
10. **Администрирование** — users (create, edit role/department/active, send set-password link),
    departments, periods (ДСК too), important contacts, audit log viewer (dsk + admin, filters, read-only).

Visual style: clean, calm, institutional. White cards on `slate-50`, primary `#1F3864` (navy),
accent `#2E75B6`. Status colours: done `emerald`, partial `amber`, in_progress `sky`, not_done `rose`,
none `slate`. Direction colours from DB. Reusable Blade components: `<x-status-badge>`,
`<x-direction-badge>`, `<x-deadline-badge>`, `<x-kpi-tile>`, `<x-filter-bar>`, `<x-empty-state>`,
`<x-card>`. Responsive down to 375 px. Every form shows validation errors inline in Russian.

## 6. Notifications (`App\Notifications\*`, channels `database` + `mail`, queued)

- Workflow: report submitted → ДСК; report returned → executors; status set → executors + observers;
  new chat message → event participants except author (database only, throttled: max 1 per event per
  user per 10 min); assigned to event → assignees; deadline changed → assignees.
- **Deadline ladder** — command `stratmonitor:deadline-reminders`, scheduled daily 09:00 (Asia/Almaty):
  for every report not yet submitted in an open period, days to effective deadline ∈ {30,14,7,3,1,0} →
  remind responsible editors; overdue day 1 → editors + department head; overdue day 3 → also ДСК
  (escalation). Deduplicated with `notification_logs` (kind e.g. `d-7`, `overdue-1`).
- **Weekly digest** — Monday 08:30: each user's open tasks and deadlines in the next 14 days.
- Personal events: `stratmonitor:personal-reminders` every 5 minutes sends reminders at `remind_at`.
- Users can turn off optional mail notifications in their profile; ladder items 1/0/overdue are mandatory.
- Telegram channel is **not** in v1 (leave a `NotificationChannels` note in README).

## 7. Security requirements (all mandatory)

1. Authorization: a Policy for every model; controllers call `authorize`/`Gate`; route-level
   `role:` middleware for dsk/admin areas. Never trust ids from the request — resolve through the
   visibility scope. Feature tests must prove that user A cannot read/modify department B's event,
   report, file, chat, export, and nobody can read someone else's personal event (including admin/dsk).
2. Authentication: Breeze login with throttling (5 attempts/min per email+IP), no registration,
   inactive users are logged out by middleware, password rules `Password::min(10)->letters()->numbers()`,
   session regenerate on login, `last_login_at` updated.
3. Files: stored on the `local` (private) disk under `attachments/{report_id}/{uuid}.{ext}`; extension
   whitelist pdf, doc, docx, xls, xlsx, jpg, jpeg, png; MIME checked by content (finfo) and must match
   the extension; max 20 MB per file (config); sha256 stored. Downloads only via an authorized controller
   with `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`; filename sanitised.
   No public URLs. Deleting a file = soft delete, allowed only while the report is draft/returned.
4. XSS: only `{{ }}` for user data; chat bodies rendered as escaped text with `nl2br(e())`. No `{!! !!}`
   with user input. JSON to JS via `@json` / `Js::from`.
5. Mass assignment: explicit `$fillable` on every model; role/department/is_active only via admin requests.
6. CSRF on all forms (default). All state-changing routes are POST/PUT/PATCH/DELETE.
7. Security headers middleware: CSP (`default-src 'self'; script-src 'self' 'unsafe-eval'` (Alpine)
   plus the Vite dev server origin only when `app()->isLocal()`; `style-src 'self' 'unsafe-inline'`;
   `img-src 'self' data:`; `object-src 'none'`; `base-uri 'self'`; `frame-ancestors 'none'`;
   `form-action 'self'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
   `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy` (camera/mic/geo off),
   HSTS only in production over HTTPS. No CDN scripts — everything via Vite.
8. Rate limits: uploads 30/min, chat 20/min, exports 5/min, imports 5/min, password reset default.
9. Excel/CSV injection: any exported cell value starting with `= + - @` or tab/CR is written as an
   explicit string with a leading apostrophe-safe escape. Imports: max 10 MB, max 5 000 rows, only
   xlsx/docx, reading done with PhpSpreadsheet/PhpWord readers (no macro execution), values trimmed.
10. ZIP export: entry names sanitised (no `..`, no absolute paths), built in a temp dir, size capped.
11. Audit log for: login, user/role changes, event CRUD, assignee/observer/deadline changes, report submit,
    return, status set/change, file upload/delete, export, import commit, period close/reopen.
12. Production config documented in README: `APP_DEBUG=false`, `SESSION_SECURE_COOKIE=true`,
    `SESSION_ENCRYPT=true`, HTTPS, queue worker, scheduler cron, daily DB + storage backups, hosting
    inside Kazakhstan (Закон РК «О персональных данных и их защите»).
13. No secrets in the repo; `.env.example` documented.

## 8. Demo data

`DemoSeeder` (only when `app()->isLocal()` or explicitly called): 1 plan (2025–2029), 5 directions,
12 departments, users for every role (`dsk@stratmonitor.test`, `admin@…`, `rector@…`, `leader@…`,
`head.science@…`, `staff.science@…` … password `Password123` — local only, printed by the seeder),
~40 events with mixed target types and executors, periods for 2026 and 2027, reports in every state
and status, a few attachments (generated tiny PDFs), chat messages, personal events.
`DatabaseSeeder` must NOT create demo users in production.

---

# §B — ARCHITECTURE RULES (put into AGENTS.md)

## Architecture (do not put everything in one file)

```
app/Enums/                 Role, TargetType, ExecutionStatus, ReportState (with label()/color() in Russian)
app/Models/                Eloquent models: $fillable explicit, casts, relations, scopes (visibleTo lives on Event)
app/Policies/              one policy per model; all authorization decisions live here
app/Http/Middleware/       EnsureRole, EnsureUserIsActive, SecurityHeaders
app/Http/Requests/         one FormRequest per write action (validation + authorize())
app/Http/Controllers/      thin controllers grouped by area: Plan/, Reports/, Review/, Dashboard/,
                           Calendar/, Contacts/, Chat/, Exports/, Imports/, Admin/
app/Services/              business logic, framework-light, unit-testable:
  Visibility/              EventVisibility (query helpers used by scope + policies)
  Reports/                 ReportWorkflow (state machine: save, submit, return, setStatus), DeadlineResolver
  Files/                   AttachmentStorage (validate, store, version, stream)
  Analytics/               ProgressCalculator, ExecutionIndex, Timeliness, DashboardQuery
  Exports/                 ExcelReportBuilder, WordReportBuilder, EvidenceZipBuilder, SafeCell
  Imports/                 SpreadsheetTableReader, WordTableReader, ImportMapper, ImportPreview, ImportCommitter
  Notifications/           DeadlineLadder, DigestBuilder
  Audit/                   AuditLogger
app/Notifications/         Laravel notification classes (queued, database + mail)
app/Jobs/                  GenerateExportJob
app/Console/Commands/      deadline reminders, personal reminders, weekly digest
resources/views/           layouts/, components/, dashboard/, events/, reports/, review/, calendar/,
                           contacts/, exports/, imports/, admin/, notifications/
resources/js/              app.js + modules (charts/dashboard.js, etc.); no inline <script> with logic
tests/Unit/                services (calculations, workflow, safe cell, mapper)
tests/Feature/             per area + tests/Feature/Security/* (IDOR, roles, files, personal events, headers)
```

Rules:
- Controllers ≤ ~120 lines; no business logic in controllers or Blade.
- Reuse `Event::visibleTo()` and policies; never write a second visibility rule.
- All user-facing text in Russian via `__()`.
- Enums are PHP backed enums; never compare raw strings in Blade.
- Every new route has a test; every security rule in SPEC §7 has a test.
- Use DB transactions for multi-row writes (workflow, import commit).
- Dates: timezone `Asia/Almaty`, display `d.m.Y`.
- No CDN assets; no new composer/npm packages (network is unavailable) — only what is installed:
  laravel/framework 12, laravel/breeze (blade), phpoffice/phpspreadsheet, phpoffice/phpword, chart.js, alpinejs, tailwind.

## Commands
- Tests: `php artisan test` (must be green at the end of every task).
- Build: `npm run build` (must succeed).
- Fresh demo DB: `php artisan migrate:fresh --seed --seeder=DemoSeeder`.

## Do not
- Do not commit, push, or run a browser. Do not edit `.env` secrets. Do not weaken tests to make them pass.


---

# §C — PHASE TASKS (one Codex run each, in order)

Prefix every Codex task with: "Read AGENTS.md and docs/SPEC.md first and follow them strictly. Do not git commit/push. Do not launch a browser. At the end reply in <=40 lines: status, files changed, php artisan test summary, npm run build result, anything not done."

## Phase 1

TASK — Phase 1 of 3: foundation. Implement fully (production quality, not stubs):

1. Config: config/stratmonitor.php (partial_weight 0.5, max_upload_mb 20, allowed extensions, ladder days [30,14,7,3,1,0], timezone Asia/Almaty). App timezone Asia/Almaty, locale ru, faker ru_RU. Copy Laravel's Russian validation messages into lang/ru/validation.php (write them yourself) + lang/ru/auth.php, passwords.php, pagination.php so all validation errors are Russian.
2. Enums (SPEC §1–2) with Russian label() and Tailwind color classes.
3. All migrations of SPEC §3 (all tables, even those used in later phases), models with $fillable/casts/relations, factories for every model.
4. Event::scopeVisibleTo per SPEC §2.1 via app/Services/Visibility/EventVisibility. Policies: Event, EventReport (view/update/submit/setStatus/return), Attachment, EventMessage, PersonalEvent (owner only — admin/dsk denied), User, Department, ReportingPeriod, StrategicPlan/Direction, AuditLog, ImportantContact. Gate::before must NOT grant blanket access to anyone.
5. Middleware: EnsureRole (`role:dsk,admin`), EnsureUserIsActive (logs out inactive users), SecurityHeaders (SPEC §7.7) registered globally for web. Remove registration (routes, views, links, tests that expect it). Strong password rules. Login throttling, last_login_at update, audit 'login'.
6. AuditLogger service + AuditLog model append-only (throw on update/delete).
7. Layout: replace Breeze layout with the sidebar app layout of SPEC §5 (navy #1F3864 sidebar, Russian labels, role-aware items, top bar with notification bell placeholder showing database unread count, user menu, mobile off-canvas sidebar via Alpine). Reusable Blade components listed in SPEC §5. Login page restyled in the same style with product name «СтратМонитор».
8. Admin area (role admin; ДСК also for periods): users CRUD (create sends Password::sendResetLink as «установить пароль»; edit role, department, position, phones, active), departments CRUD, reporting periods CRUD (+ close/reopen), important contacts CRUD, audit log viewer (dsk+admin, filters by user/action/date, paginated, read-only).
9. Plan management (dsk): strategic plan + 5 directions edit; events CRUD with assignees (departments and/or officials, lead flag, responsible user per department assignment — responsible must belong to that department), observers. Events list with filters (direction, department, status of current period, year, overdue, due this week, search) + pagination, using visibleTo. Event card page skeleton with tabs (Отчёт / История / Документы / Чат / Журнал) — tabs content for report/chat/files will be built in phase 2; show the event header, target, executors, observers, journal (audit entries of that event) now.
10. «Мои задачи» page: events where the user is an executor (department head / responsible staff / official), grouped per SPEC §5.4 (use report state if report exists, else «Нужно заполнить»).
11. DemoSeeder per SPEC §8 (rich, realistic Russian university data: directions like «Качество образования», «Научная деятельность и инновации», «Интернационализация», «Цифровая трансформация», «Кадровый потенциал и устойчивое развитие»). DatabaseSeeder must not create demo users unless local.
12. Tests: feature tests for roles/visibility (department A vs B, official, observer, leadership, admin), no registration route, inactive user logout, security headers present, admin-only routes forbidden to others, audit log immutability, event CRUD only for dsk, responsible-user validation. Unit tests for EventVisibility.
Finish with `php artisan test` green and `npm run build` OK. Run `php artisan migrate:fresh --seed --seeder=DemoSeeder` once to be sure seeding works (sqlite database/database.sqlite).

## Phase 2

TASK — Phase 2 of 3: report workflow, files, review, chat, calendar, contacts. Phase 1 (foundation) is already implemented in this repo — read the existing code first and build on it (reuse Event::visibleTo, policies, components, AuditLogger, layout). Implement fully:

1. app/Services/Reports/ReportWorkflow — the only place that changes EventReport state: getOrCreate(event, period), saveDraft, submit (sets submitted_at/by, late flag computed via DeadlineResolver), returnForRework (dsk, comment required), setStatus (dsk only; partial/not_done require comment; change of existing status requires reason; writes ReportStatusHistory; state → accepted), reopen (dsk). Wrap in DB transactions, audit every transition, dispatch notifications (step 6). Invalid transitions throw a domain exception shown as a Russian flash error.
2. app/Services/Reports/DeadlineResolver — effective deadline = report.deadline_override ?? period.submission_deadline; current period resolution for a date; whether the period is open for submission.
3. app/Services/Files/AttachmentStorage per SPEC §7.3: validate extension whitelist + finfo MIME match + size; store on private local disk under attachments/{report_id}/{uuid}.{ext}; sha256; versioning (uploading a file with the same original name creates version n+1 with previous_id); stream download with safe headers; soft delete only while draft/returned. Controller routes with throttle (uploads 30/min).
4. Event card tabs (replace phase-1 placeholders): «Отчёт» — period selector (current period default), report form for editors (actual value per target type with progress bar; binary as Да/Нет), comment, multi-file upload, «Сохранить черновик», «Отправить на проверку»; read-only view for others; ДСК review panel (status select of 4 statuses with colour, comment, «Присвоить статус», «Вернуть на доработку» with comment, «Открыть повторно», deadline override for this event+period). «История» — all periods with state/status/status history. «Документы» — all attachments grouped by period with versions, download, delete when allowed. «Чат» — messages (escaped text, nl2br), post form (throttle 20/min), system messages for submit/return/status; participants = assignees' users (dept heads, responsible staff, officials), observers, ДСК; poll for new messages every 15 s via a small JS module fetching a JSON endpoint authorized by policy (no websockets). «Журнал» keep.
5. «Проверка» page (dsk): queue of submitted reports (oldest first), filters direction/department/period, counts, link to the event card review panel.
6. Notifications (queued, database + mail, Russian texts, mail templates with app branding): ReportSubmitted → all dsk users; ReportReturned → editors; StatusAssigned → editors + observers; NewChatMessage → participants except author (database only, throttle 1 per event per user per 10 min via cache); AssignedToEvent → new assignees' users (on event create/update in plan management); DeadlineChanged → editors. Bell dropdown in the top bar: last 10, unread count, mark one/all read, link to the event. Profile page: toggle «получать необязательные письма» (users.mail_optional boolean, migration).
7. Calendar (SPEC §5.6): month grid with prev/next, showing visible event deadlines (event.deadline and effective report deadlines of the current period) colour-coded by status, period submission deadlines, and the user's own PersonalEvents; CRUD for personal events (owner only via policy; even admin/dsk get 403/404 on others'); mobile list view. Command stratmonitor:personal-reminders (every 5 min) sends PersonalEventReminder at remind_at once (reminded_at).
8. Contacts page (SPEC §5.7): tabs Сотрудники / Департаменты / Важные номера, search (name, position, department, phone), tel:/mailto: links; only active users.
9. Tests: workflow unit tests (all transitions, invalid ones, comment rules, late flag); feature tests: only dsk can set status (staff/dept_head/official/leadership/observer → 403, also via direct POST), editors per SPEC §2.2 (staff responsible vs not responsible, dept_head, official, observer cannot edit), closed period blocks submit, file upload rejects .php/.html/.svg/.exe and mismatched MIME (e.g. text renamed .pdf), file download forbidden for other department, deleted-after-submit forbidden, chat read/post forbidden for non-participants, chat XSS escaped, personal events isolation (admin and dsk cannot see/edit others'), notifications dispatched (Notification::fake), reminders command idempotent.
Finish with `php artisan test` green, `npm run build` OK, and `php artisan migrate:fresh --seed --seeder=DemoSeeder` working (extend the DemoSeeder with reports in every state, attachments (tiny generated PDFs stored via AttachmentStorage), messages, personal events, notifications).

## Phase 3

TASK — Phase 3 of 3: dashboards, analytics, exports, imports, deadline ladder, digest. Phases 1–2 are implemented — read the code first and build on it (Event::visibleTo, policies, ReportWorkflow, DeadlineResolver, AttachmentStorage, components). Implement fully:

1. app/Services/Analytics: ProgressCalculator, ExecutionIndex, Timeliness (SPEC §4), DashboardQuery (filters: plan year, period, direction, department, status; always restricted by visibleTo; per-department counts every assigned department). Efficient queries (no N+1; eager loading / aggregate queries), works on SQLite, MySQL and PostgreSQL.
2. Dashboard page (SPEC §5.1) as the «Главная» route: filter bar (GET params, persisted in query string), KPI tiles, Chart.js charts in resources/js/charts/dashboard.js (doughnut by status, stacked bar by direction, horizontal bar department rating by execution index with on-time % in tooltip, line of execution index by period), «Горящие сроки» list (next 14 days, overdue first), department table (assigned, done, partial, in progress, not done, not assessed, index %, on-time %, avg delay days, overdue). Chart data delivered via a JSON endpoint (authorized, uses the same DashboardQuery) or @json in the page — no inline logic scripts. Clicking a chart segment navigates to the events list with the matching filter (status/direction/department params must be supported by the events list). Empty states. Same dashboard for all roles, limited by visibility.
3. Exports (dsk, leadership; SPEC §5.8): form with date range (any range; include reports of periods overlapping the range), direction, department, status; formats xlsx, docx, zip. GenerateExportJob (queued; tests use sync) writes into private storage exports/{user_id}/{uuid}.{ext}; exports list with status + download (owner only; policy). Builders:
   - ExcelReportBuilder: sheets «Сводка» (KPIs, index, per-direction table), «Мероприятия» (code, direction, title, executors, target, actual, progress %, deadline, submitted at, on time, status, ДСК comment, files count), «Департаменты» (analytics table), «Доказательства» (event code, file name, version, uploaded by/at, sha256); header styling, freeze panes, autofilter, column widths; every text cell through SafeCell (formula-injection escaping, explicit string type).
   - WordReportBuilder: title page (university plan title, period range, generated date), summary with KPIs and per-direction table, then per direction a table of events with status and comments, and a list of evidence per event; Russian, A4, readable styles.
   - EvidenceZipBuilder: folders <direction number>. <short title>/<event code>/<version>_<sanitised original name>, plus the Excel report inside the zip; sanitised names (no .., no slashes, length limit), total size cap from config (e.g. 2 GB) with a clear error.
   Throttle 5/min, audit 'export'.
4. Imports (dsk; SPEC §5.9): ImportBatch flow pages: upload (.xlsx/.docx, max 10 MB, MIME by content) → SpreadsheetTableReader (choose sheet, header row auto-detect: first row with ≥3 non-empty cells) / WordTableReader (choose table) → mapping page (select for each target field: code, title, direction number, executors (comma/semicolon separated department short names or names, or official names), target value, unit, deadline, actual value, status text, comment; ImportMapper remembers the last mapping per header signature) → preview (ImportPreview: per row parsed values + errors: unknown direction/department/official, bad number/date, duplicate code within file; action create/update/skip; status text normalised from «исполнено», «частично исполнено», «в работе», «не исполнено», «+», «-» etc.) → commit (ImportCommitter in a transaction: create/update events and assignees; for rows with actual/status, create the report for the chosen period; statuses are applied via ReportWorkflow::setStatus with comment «Импорт» only if the ДСК ticked «Применить статусы из файла», otherwise stored as executor comment). Max 5 000 rows. Audit 'import'. Provide tests/fixtures: a sample xlsx and docx generated in tests with PhpSpreadsheet/PhpWord.
5. Deadline ladder (SPEC §6): DeadlineLadder service + command stratmonitor:deadline-reminders (daily 09:00 Asia/Almaty) with dedupe via notification_logs; DeadlineReminder / OverdueEscalation notifications; mandatory ones ignore mail_optional. Weekly digest command stratmonitor:weekly-digest (Mon 08:30) via DigestBuilder + WeeklyDigest notification (only users with open items). Register all schedules in routes/console.php.
6. README.md (Russian): what the system is, roles, local setup (composer install, npm ci, cp .env.example, key:generate, migrate --seed DemoSeeder, demo logins), queue worker + scheduler, production checklist (SPEC §7.12 + backups + Kazakhstan hosting), project structure, how to run tests. Update .env.example with the needed keys (QUEUE_CONNECTION=database, mail, APP_TIMEZONE, SESSION_* secure flags commented for prod).
7. Tests: unit tests for calculators (index with/without partial, timeliness, multi-department counting), SafeCell, ImportMapper/Preview normalisation, zip name sanitising; feature tests: dashboard numbers equal for a known dataset, staff dashboard excludes other departments, exports only dsk/leadership, export download only by owner, excel contains escaped formula text, docx/zip generated, import full flow xlsx and docx, import forbidden for non-dsk, statuses not applied without the checkbox, ladder sends correct kinds once per day and escalates on overdue day 3.
Finish with `php artisan test` green, `npm run build` OK, `php artisan migrate:fresh --seed --seeder=DemoSeeder` working.

## Phase 4 — security review and acceptance
1. Codex read-only review of the whole repo against SPEC §7 and §2 (IDOR, policy gaps, visibility leaks
   in dashboards/exports/JSON endpoints, file upload/download, XSS, mass assignment, CSRF, rate limits,
   formula injection, zip slip, personal-event isolation, secrets). Output: verified findings with
   file:line and a failing scenario. Then a Codex fix run with a regression test per finding.
2. `composer audit` and `npm audit` clean (or documented).
3. Acceptance in the browser (by Claude): every role logs in and sees only what SPEC allows; full cycle
   executor fills report + uploads file → submits → ДСК returns → executor fixes → ДСК sets «Частично
   исполнено» with comment → notifications appear → dashboard numbers change → Excel/Word/ZIP export
   for 01.01–30.09 downloads and opens → import of an xlsx report works → personal event invisible to ДСК.
4. Deliver: summary in Russian of what was built, how to run it, demo logins, what is not in v1
   (Telegram, SSO/LDAP, 2FA, ЭЦП) and recommended next steps.
