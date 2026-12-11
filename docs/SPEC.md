# СтратМонитор specification

This document is the single source of truth for the university CRM that monitors the Strategic Development Plan («Стратплан»). The process owner is **ДСК**, the Департамент стратегии и качества корпоративного управления.

Use Python 3.14 through `.venv/bin/python`, Django 5.2 LTS, openpyxl, python-docx, and psycopg 3. `requirements.txt` pins the installed Python dependencies. Use SQLite by default for local development and tests, and PostgreSQL in production. Run the same suite on PostgreSQL with `TEST_DB=postgres POSTGRES_DB=stratmonitor_dev .venv/bin/python manage.py test`. Use portable Django migrations and ORM queries. Raw SQL is prohibited. The sandbox has no network. Use the installed Python and npm dependencies and add no packages.

The frontend uses Django templates, Alpine.js, Tailwind CSS v4 through `@tailwindcss/cli`, and Chart.js. Add the `npm run build` scripts to `package.json` to compile `frontend/app.css` with the Tailwind CLI and bundle `frontend/app.js`, `frontend/charts/dashboard.js`, and `frontend/modules/*.js` with esbuild into `static/dist/`. Load assets from the application with Django's `{% static %}` tag. CDN assets and inline JavaScript logic are prohibited. Pass server-rendered data to JavaScript through `json_script`. Authorized JSON endpoints may serve dynamic data.

The project package is `config/` (`settings.py`, `urls.py`, `wsgi.py`, `asgi.py`, and a small `.env` loader in `env.py` using the standard library). `config/settings.py` reads environment variables, documented in `.env.example`, and defines `STRATMONITOR` with `partial_weight = 0.5`, `max_upload_mb = 20`, `allowed_extensions` from §7.3, `ladder_days = [30, 14, 7, 3, 1, 0]`, `import_max_mb = 10`, `import_max_rows = 5000`, and `zip_max_bytes = 2 * 1024**3`. The dict also defines the 14-day reporting horizon, the 200-row import queue threshold, and rate limits (§7.8). The administrator's system settings in the database override defaults for the organization name, partial weight, optional mail, and per-file evidence size. The evidence limit is capped at `MAX_UPLOAD_MB` (20 MiB by default). An explicit profile mail preference takes precedence over the system default, which applies to unset preferences. Use `AUTH_USER_MODEL = "accounts.User"` and the custom screens in `adminpanel` for end-user administration. `django.contrib.admin` may stay disabled.

| App under `apps/` | Responsibility |
| --- | --- |
| `core` | Enums, authorization helper and role guards, middleware, rate limiting, jobs and worker, template tags and components, base layout, shared utilities. |
| `accounts` | Custom `User`, `Department`, roles, email login/logout, set-password flow, profile. |
| `plan` | `StrategicPlan`, `Direction`, `Event`, `EventAssignee`, `EventObserver`, event visibility. |
| `reports` | `ReportingPeriod`, `EventReport`, `ReportStatusHistory`, `Attachment`, workflow, deadline resolver, attachment storage, review queue. |
| `chat` | `EventMessage`, event chat. |
| `calendar_app` | `PersonalEvent`, calendar. |
| `contacts` | `ImportantContact`, contacts page. |
| `notifications` | `Notification` database channel, `NotificationLog`, notification service, reminders and digest. |
| `analytics` | Calculators, `DashboardQuery`, dashboard and chart data. |
| `exports` | `Export`, queued generation, builders, `SafeCell`. |
| `imports` | `ImportBatch`, `ImportRow`, readers, mapper, preview, committer. |
| `audit` | Append-only `AuditLog`, `AuditLogger`. |
| `adminpanel` | Administration screens for users, departments, periods, important contacts, and the audit viewer. |

All user-facing strings are in Russian. The `ok` and `unavailable` probe bodies are fixed machine protocol tokens. Use `gettext` (or `gettext_lazy` for declarations) and `{% translate %}` so Kazakh and English translations can be added later. Set `LANGUAGE_CODE = "ru"`, `TIME_ZONE = "Asia/Almaty"`, and `USE_TZ = True`. Display dates as `d.m.Y` in Almaty local time. Use Django's built-in Russian translations for standard messages and translate custom validation and UI text. Define choice types in `apps/core/enums.py` with Django `models.TextChoices` or `models.IntegerChoices`, Russian labels, and a `color` helper returning Tailwind classes where applicable. Templates use enum-aware helper properties and tags for state and role checks.

## 1. Domain glossary

| Term | Code name | Meaning |
| --- | --- | --- |
| Направление | `Direction` | One of five strategic directions, numbered 1–5, with a title and colour. |
| Мероприятие | `Event` | A plan item with a target, deadline, and executors. |
| Исполнитель | `EventAssignee` | A department or an individual user such as a rector or vice-rector with role `official`. One assignment is the lead «Главный исполнитель» (`is_lead`). Other assignments are «Соисполнитель». A department assignment may name a responsible staff member of that department (`responsible_user_id`). |
| Наблюдатель | `EventObserver` | A user who can view the event, its reports, evidence files, and chat and receive notifications. Observer access grants no editing rights. |
| Отчётный период | `ReportingPeriod` | Two periods per year. `half=1` covers 1 January–30 September and `half=2` covers 1 October–31 December. ДСК sets the submission deadline and can close or reopen the period. |
| Отчёт | `EventReport` | One report per event per period, prepared jointly by the event's executors. |
| Подтверждающий документ | `Attachment` | Versioned evidence file attached to a report. |
| Статус исполнения | `ExecutionStatus` | `done` ИСПОЛНЕНО, `partial` ЧАСТИЧНО ИСПОЛНЕНО, `in_progress` В РАБОТЕ, `not_done` НЕ ИСПОЛНЕНО. Only ДСК sets it. |
| Состояние отчёта | `ReportState` | `draft` Черновик, `submitted` Отправлен (на проверке), `returned` Возвращён на доработку, `accepted` Принят (status assigned). This workflow state is independent of the execution status. |
| Тип цели | `TargetType` | `amount` for a decimal sum in тенге, `percent` for a percentage (0–100 or higher) or a count with a unit, `binary` for done or not done («+/−»). |
| Личное событие | `PersonalEvent` | Calendar item visible only to its owner, including when another user is ДСК, admin, or a superuser. |

## 2. Roles (`Role`, stored in `users.role`)

| Value | Russian label | Access |
| --- | --- | --- |
| `admin` | ИТ-администратор | Manage users, departments, important contacts, and system settings. Read-only access to plan data. The role grants no access to other users' personal events and no authority to set execution statuses. |
| `dsk` | ДСК | Full plan management, including CRUD for directions, events, assignees, observers, periods and deadlines. Sees all events, reviews and returns reports, sets execution statuses, exports, imports, and manages important contacts. |
| `leadership` | Руководство | Read-only access to all events, reports, files, and dashboards. Can export and post in event chats. |
| `dept_head` | Руководитель департамента | Sees events assigned to their department, personally assigned events, and observed events. Assigns the responsible staff member for their department's assignment. Edits and submits reports for events assigned to their department. |
| `staff` | Сотрудник департамента | Sees events assigned to their department, personally assigned events, and observed events. Edits and submits reports only when named as the responsible user on their own department's assignment. |
| `official` | Должностное лицо (ректор, проректор) | Sees personally assigned and observed events, plus any access granted by the general visibility rule. Edits and submits reports for their personal assignments. |

Any user may be added as an observer of an event. Observation is an event relationship independent of the user's role and does not grant report write access. `is_superuser` grants no application permissions. Period management and audit-viewer permissions are specified in §5.10.

### 2.1 Event visibility

Implement the central predicate once in `apps/plan/visibility.py` as `EventQuerySet.visible_to(user)`, exposed through the custom `Event` manager as `Event.objects.visible_to(user)`. For authenticated, active users:

- `dsk`, `leadership`, and `admin` can see all non-deleted events.
- Other users can see an event when it has a department assignment for their department, has a user assignment for their own user ID, or lists them as an observer. A missing department never matches a department assignment. An event appears once when multiple paths grant access.

Every event list, search, dashboard aggregate, calendar, chat, file download, export, and JSON endpoint must use this queryset or permissions built on it. Reports, evidence, workflow history, and messages inherit their event's visibility. View-specific permissions such as chat participation and export ownership also apply. Resolve request-supplied event IDs with `get_object_or_404(Event.objects.visible_to(user), pk=...)`. Scope child lookups to that same visible event queryset, including when the request supplies only a child ID or supplies both a parent and a child ID. Apply event visibility to data read inside background export jobs too.

Keep model/action permission functions or classes in one `permissions.py` per app, such as `can_view_event(user, event)`, `can_edit_report`, and `can_set_status`. Use `apps/core/authz.py::authorize(user, perm, obj)` at the action boundary. Return `Http404` for objects outside the user's visibility and raise `PermissionDenied` (403) for forbidden actions on visible objects. Use `@role_required(...)` or `RoleRequiredMixin` from `apps/core/authz.py` to guard role-specific routes. These feature-level guards run before object lookup and return 403 for an authenticated user without the required role, regardless of the ID. A user who passes the guard receives 404 for an out-of-scope object, including an import or export owned by another user.

### 2.2 Report editing and submission

Editing and submitting require a report in `draft` or `returned`, an unclosed period, and one of these roles and assignments:

- `dsk` can fill in and submit on behalf of executors for any visible event, subject to the same state and period conditions.
- `official` must be a personal user assignee of the event.
- `dept_head` must belong to an assigned department.
- `staff` must be `responsible_user_id` on their department's assignment.

Observers acting solely as observers, leadership, and admin cannot edit or submit. Submission opens on `submission_opens_on`. Once open, executors can submit after the effective deadline until the period is closed. Record whether the submission was late. ДСК can reopen a period and can reopen a report through the workflow.

### 2.3 Execution status and workflow

Only `dsk` can set or change `execution_status`. Enforce this through permissions, a dedicated `@role_required("dsk")` route, its Django form, and the workflow. `partial` and `not_done` require a comment. Changing an existing status requires a reason. Preserve the comment and reason in the history and audit records. Each status assignment or change creates a `ReportStatusHistory` entry and an audit record and moves the report to `accepted`.

`ReportWorkflow` is the sole writer of workflow state. It retrieves or creates the unique event/period report, saves drafts, submits with actor and timestamp, returns reports for rework with a required ДСК comment, assigns statuses, and reopens reports for editing. Use transactions for transitions and related history and audit writes. Invalid transitions produce a domain error shown in Russian. Submit, return, and status assignment produce system chat messages and the notifications in §6.

## 3. Django data model and migrations

Set `Meta.db_table` to the table names below. Unless stated otherwise, `id` is the standard auto-generated PK, FKs use the named model and retain the `<field>_id` column, dates are `DateField`, and timestamps are timezone-aware `DateTimeField`. “Timestamps” means `created_at` and `updated_at`. Report and event numeric writes accept up to 15 digits total, including up to two fractional digits, for consistent SQLite and Excel precision. Existing values can occupy the full field width. Enforce uniqueness and range constraints in migrations where representable with Django's portable constraints, and enforce domain rules in forms and write services as well. Use explicit form field lists and model relationships. Nullable fields that represent pending workflow results stay empty until the corresponding action occurs.

| Django model and database table | Fields and constraints |
| --- | --- |
| `accounts.Department` → `departments` | `id`, `name` and `short_name` (`CharField`), `landline` and `room` (nullable `CharField`), `email` (nullable `EmailField`), `head_user` (nullable FK to `accounts.User`, `on_delete=SET_NULL`), `is_active` (`BooleanField`), timestamps. |
| `accounts.User` → `users` | Custom Django auth model with `id`, name fields for ФИО, unique `email` (`EmailField`, login identifier), password hash and normal Django auth fields. `role` (`CharField`, `Role`, default `staff`), `department` (nullable FK to `Department`), `position`, `phone_mobile`, `phone_internal` (`CharField`), `is_active` (`BooleanField`, default `True`), nullable `last_login_at`, timestamps. `mail_optional` (`BooleanField`, added in phase 2) is the profile preference for optional mail. There are no public registration routes, templates, or links. Admin creates users and sends a set-password link. |
| `plan.StrategicPlan` → `strategic_plans` | `id`, `title` (`CharField`), `year_from`, `year_to` (`PositiveSmallIntegerField`), `approval_ref` (`CharField`, приказ №), `approved_at` (`DateField`), `is_active` (`BooleanField`). |
| `plan.Direction` → `directions` | `id`, `strategic_plan` (FK), `number` (`PositiveSmallIntegerField`, 1–5 inclusive), `title` (`CharField`), `description` (`TextField`), `color` (`CharField`, hex colour). Unique `(strategic_plan, number)`. |
| `plan.Event` → `events` | `id`, `direction` (FK), `code` (e.g. `2.4.1`) and `title` (`CharField`), `description` (`TextField`), `target_type` (`CharField`, `TargetType`), `target_value` (nullable `DecimalField(max_digits=18, decimal_places=2)`, null for binary), `unit` (nullable `CharField`, e.g. «тг», «%», «чел.»), `target_year` (`PositiveSmallIntegerField`), `deadline`, `created_by` (FK to `User`), timestamps, nullable `deleted_at` for soft deletion. Code is unique within the plan implied by the direction. Store a `strategic_plan` FK on the event as the key for a portable `UniqueConstraint` on `(strategic_plan, code)`. Derive it from `direction.strategic_plan` on every write, including imports and changes of direction. Preserve that agreement when managing directions. |
| `plan.EventAssignee` → `event_assignees` | `id`, `event` (FK), `assignable_type` and `assignable_id` (Django `GenericForeignKey` using a `ContentType` FK stored as `assignable_type` and a `PositiveBigIntegerField` ID), `is_lead` (`BooleanField`), `responsible_user` (nullable FK to `User`). Unique `(event, assignable_type, assignable_id)`. Whitelist `Department` and `User` targets and validate target existence. Assign an individual as an official and require a department's responsible staff member to belong to that department. Enforce exactly one lead on the full assignment set when saving an event, with a conditional unique constraint for at most one lead per event. |
| `plan.EventObserver` → `event_observers` | `event` and `user` (FKs), `added_by` (FK to `User`), timestamps. `CompositePrimaryKey("event_id", "user_id")` supplies the primary key and uniqueness. |
| `reports.ReportingPeriod` → `reporting_periods` | `id`, `year` (`PositiveSmallIntegerField`), `half` (`PositiveSmallIntegerField`, `IntegerChoices`, restricted to 1 or 2), `starts_on`, `ends_on`, `submission_opens_on`, `submission_deadline`, nullable `closed_at`. Unique `(year, half)`. Period boundaries follow §1. |
| `reports.EventReport` → `event_reports` | `id`, `event` and `reporting_period` (FKs), `state` (`CharField`, `ReportState`), `actual_value` (nullable `DecimalField(max_digits=18, decimal_places=2)`), `actual_binary` (nullable `BooleanField`), `executor_comment` (`TextField`), nullable `deadline_override`, nullable `submitted_at` and `submitted_by` (FK to `User`), nullable `submitted_deadline` (deadline at submission) and `submitted_late` (Boolean), `revision` (positive integer), nullable `returned_at`, `return_comment` (`TextField`), `execution_status` (nullable `CharField`, `ExecutionStatus`), `status_comment` (`TextField`), nullable `status_set_by` (FK to `User`) and `status_set_at`, timestamps. Unique `(event, reporting_period)`. |
| `reports.ReportStatusHistory` → `report_status_histories` | `id`, `event_report` (FK), nullable `from_status` and required `to_status` (`CharField`, `ExecutionStatus`), `comment` and `reason` (`TextField`), nullable `reviewed_revision` (positive integer), `user` (FK), `created_at`. |
| `reports.Attachment` → `attachments` | `id`, `event_report` (FK), `original_name`, `disk`, `path`, `mime`, `sha256` (`CharField`, SHA-256 hex uses 64 characters), `size` (`PositiveBigIntegerField`, bytes), `version` (`PositiveIntegerField`), `previous` (nullable self-FK), `uploaded_by` (FK to `User`), timestamps, nullable `deleted_at` for soft deletion. |
| `chat.EventMessage` → `event_messages` | `id`, `event` (FK), `user` (nullable FK, null identifies a system message), `body` (`TextField`), timestamps. |
| `calendar_app.PersonalEvent` → `personal_events` | `id`, `user` (owner FK), `title` (`CharField`), `notes` (`TextField`), `starts_at`, nullable `ends_at`, `remind_at`, and `reminded_at`, timestamps. |
| `contacts.ImportantContact` → `important_contacts` | `id`, `title`, `phone` (`CharField`), `note` (`TextField`), `sort` (`IntegerField`), timestamps. Stores emergency and other important numbers. |
| `audit.AuditLog` → `audit_logs` | `id`, `user` (nullable FK), `action`, `subject_type` (`CharField`), `subject_id` (`CharField`, subject identifier), `changes` (`JSONField`), `ip` (`GenericIPAddressField`), `user_agent` (`TextField`), `created_at`. Append-only. Expose no update or delete routes or services, and guard model and queryset update and delete paths, including indirect deletion. |
| `notifications.NotificationLog` → `notification_logs` | `id`, `user` and `event_report` (FKs), `kind` (`CharField`), `sent_on` (`DateField`). Unique `(user, event_report, kind)`. |
| `exports.Export` → `exports` | `id`, `user` (owner FK), `format` (`CharField`, `xlsx`, `docx`, `zip`), `filters` (`JSONField`), `status` (`CharField`, `queued`, `running`, `done`, `failed`), `path` (`CharField`), `error` (`TextField`), nullable `finished_at`, timestamps. |
| `imports.ImportBatch` → `import_batches` | `id`, `user` (FK), `original_name` and `path` (`CharField`), `source_type` (`CharField`, `xlsx`, `docx`), `status` (`CharField`, `uploaded`, `mapped`, `previewed`, `committed`, `failed`), `headers`, `mapping`, and `summary` (`JSONField`), timestamps. |
| `imports.ImportRow` → `import_rows` | `id`, `import_batch` (FK), `row_number` (`PositiveIntegerField`), `raw`, `parsed`, and `errors` (`JSONField`), `action` (`CharField`, `create`, `update`, `skip`), timestamps. |
| `notifications.Notification` → `notifications` | `id`, `user` (recipient FK), `kind` (`CharField`), `event` (nullable FK for notifications without a plan event), `text` (`TextField`), nullable `read_at`, timestamps. This table is the database notification channel. |
| `core.Job` in `apps/core/jobs.py` → `jobs` | `id`, `name` (`CharField`), `payload` (`JSONField`), `status` (`CharField`, `queued`, `running`, `done`, `failed`), `attempts` (`PositiveIntegerField`), `error` (`TextField`), `run_after` (`DateTimeField`). Register the model for Django's model discovery and migrations. |

## 4. Calculations

Implement and unit-test the calculators in `apps/analytics/`. `DashboardQuery` applies filters to visible events and their reports, including per-department aggregates.

- `ProgressCalculator` returns `min(actual_value / target_value, 1)` for a numeric amount or percentage. For a binary target, return `1` when `actual_binary` is true and `0` otherwise. An absent numeric target or actual value yields no numeric result. Treat a zero numeric target as undefined to avoid division by zero.
- `ExecutionIndex` returns `(done + w × partial) / assessed`, with the resolved system setting for `w` in the dashboard and exports. A directly constructed calculator without a weight uses `STRATMONITOR["partial_weight"]` (default `0.5`). Fully done percentage is `done / assessed`. Assessed reports have one of the four execution statuses. Count reports without a status separately as «не оценено». With no assessed reports, display the ratios as unavailable.
- `DeadlineResolver` uses `report.deadline_override` when set and otherwise `period.submission_deadline`. It resolves the current period for a date and whether submissions are open. Compare timestamps with the inclusive deadline in Almaty local time so a submission made on the deadline date is on time. Submission snapshots the effective deadline and late flag. For timeliness, use the recorded deadline first. If only the legacy late flag exists, use it without computing days late. If neither was recorded, use the current effective deadline. `Timeliness` reports on-time percentage among submitted reports, average days late among late submissions, and overdue count for reports that have not been submitted and are past the effective deadline.
- Sort the department rating by execution index descending, then on-time percentage descending. Count an event assigned to several departments once for each of them in per-department analytics.
- Count saved reports separately from missing reporting obligations in dashboard, Excel and Word summaries. «Не оценено» counts saved reports without an execution status. A missing obligation requires an assignee and an applicable open reporting window.

## 5. Screens

Use a Russian sidebar layout. Sidebar items are «Главная», «Мои задачи», «Мероприятия», «Проверка» (ДСК), «Календарь», «Контакты», «Отчёты и выгрузка» (ДСК and leadership), «Импорт» (ДСК), and «Администрирование» (admin, with «Периоды» and authorized audit access for ДСК). The top bar has a user menu and a notification bell with unread count, a dropdown showing the latest 10 notifications, actions to mark one or all read, and a link to the event when applicable.

### 5.1 Dashboard («Главная»)

Show KPI tiles for «Всего мероприятий», «Исполнено, %», «Индекс исполнения», «Просрочено», and «На проверке». Show a status doughnut, stacked bar by direction, horizontal department rating with on-time percentage in the tooltip, and line of execution index by period. The «Горящие сроки» list covers overdue obligations and the next 14 days across applicable open reporting windows and links to each report period. An explicit period filter scopes the list. Show the KPI formulas with the configured partial weight. The department table shows assigned, done, partial, in progress, not done, not assessed, index percentage, on-time percentage, average delay in days, and overdue count.

Filters are plan year, period, direction, department, and status, persisted in the GET query string. Clicking a chart segment opens the events list with the matching filters. Use the same `DashboardQuery` for the page and any authorized data endpoint. The dashboard works for every role and displays only results from `visible_to(user)`. Render empty states when there is no data.

### 5.2 Events («Мероприятия»)

Provide a sortable, paginated table. Filter by direction, department, executor, status, period, year, overdue, and «Срок на этой неделе». Search by event code or title. Default report filters to the current period where applicable. ДСК can create, edit, and soft-delete events. ДСК manages the strategic plan and directions, department and official assignments, lead, responsible staff, and observers. Department heads may assign the responsible staff member on their own department's assignment.

With an explicit or current reporting period, the overdue filter uses the shared reporting obligation rule. Without either period, it lists visible events whose event deadline is before today's date in Almaty.

### 5.3 Event card

Show code, direction badge, title, target, deadline, executors with the lead marked, and observers. Provide «Отчёт», «История периодов», «Документы», «Чат», and «Журнал» tabs.

- «Отчёт» defaults to the current period and has a period selector. Editors see actual value with progress or «Да»/«Нет» for binary, executor comment, multiple uploads, «Сохранить черновик», and «Отправить на проверку». Other viewers see the read-only report. The ДСК review panel shows four statuses with colours, status comment, «Присвоить статус», «Вернуть на доработку» with a comment, «Открыть повторно», and a deadline override for this event and period.
- «История периодов» shows all periods, report states, execution statuses, and status history. «Документы» shows evidence grouped by period and version, with authorized download and soft deletion. Uploading a file with the same original name creates the next version linked by `previous_id`.
- «Чат» displays escaped messages with preserved line breaks, supports authorized posting, and polls an authorized JSON endpoint every 12–18 seconds with jitter while the tab is visible. The participant set is department heads and responsible staff of assigned departments, assigned officials, observers, and ДСК. Leadership also has chat read/post permission. Other non-participants cannot read or post. Admin's read-only restriction applies if the admin is a participant. Posting does not grant report editing rights. Display system messages for submit, return, and status assignment.
- «Журнал» shows audit entries for the event. IP addresses and user agents are available only in the restricted administration audit viewer.

### 5.4 My tasks («Мои задачи»)

Show events where the user is an eligible executor (assigned department head, responsible staff member, or personally assigned official). Group them into «Требует действия» for `draft` and `returned` in open periods, «На проверке», and «Завершено». Show «Нужно заполнить» when a report has yet to be created. Display deadline badges.

### 5.5 Review («Проверка»)

ДСК sees the queue of submitted reports ordered oldest first, with counts and filters for direction, department, and period. Each item opens the event card's review panel.

### 5.6 Calendar («Календарь»)

Show a month grid with previous/next navigation, visible plan event deadlines, effective report deadlines for the current period, period submission deadlines, and the signed-in user's personal events. Colour-code event/report deadlines by status. Mobile uses a list view. Personal event create, read, update, and delete are strictly owner-only for all roles.

### 5.7 Contacts («Контакты»)

Provide «Сотрудники», «Департаменты», and «Важные номера» tabs. List active users with ФИО, position, department, email, and internal number. Display and search a user’s mobile number only when the user has opted in from their profile. The preference defaults to off. List departments with landline, room, email, and head. Provide search by name, position, department, and phone, with `tel:` and `mailto:` links as applicable. Admin and ДСК manage important numbers.

### 5.8 Reports and exports («Отчёты и выгрузка»)

ДСК and leadership can request an Excel, Word, or evidence ZIP export over any date range, such as 01.01–30.09. Include reports for periods overlapping the range and allow direction, department, and status filters. Generate exports through the DB job queue into private `exports/{user_id}/{uuid}.{ext}` storage. The list shows the user's own exports, status, and authorized download links. Download is owner-only and subject to the export permission. Apply §7.8–7.11.

- `ExcelReportBuilder` uses openpyxl. «Сводка» contains KPIs, index, and a per-direction table. «Мероприятия» contains code, direction, title, executors, target, actual, progress percentage, deadline, submission date, on-time flag, status, ДСК comment, and evidence count. «Департаменты» contains the analytics table. «Доказательства» contains event code, filename, version, uploader, upload date, and SHA-256. Style headers, freeze panes, set autofilters and column widths, and pass every text cell through `SafeCell`. Use the same reporting obligations as the dashboard to count existing reports and missing reports in the summary. Add «Обмен» with the plan ID, event code, period key, direction number, target type and value, actual, unit, separate event and report deadlines, executor and ДСК comments, and status.
- `WordReportBuilder` uses python-docx. Produce a Russian A4 report with the plan title, department scope, reporting periods named «Январь — сентябрь YYYY» or «Октябрь — декабрь YYYY», date range, and generation date on the title page. Use Times New Roman 14 for body text and 12 for tables with single spacing. Number the headings, use landscape sections for wide tables, repeat table headers, and include a «стр. X из Y» footer and a ДСК signature and date block. List evidence per event with attachment IDs.
- `EvidenceZipBuilder` includes the Excel report and stores evidence as `<direction number>. <full title>/<event code>/<period key>/<version>_<sanitised original name>`. Normalize and truncate each component by UTF-8 byte length, add ID suffixes or prefixes to disambiguate collisions, and show a clear Russian error if the configured size cap is exceeded (§7.10).

### 5.9 Import («Импорт»)

ДСК uploads an `.xlsx` or `.docx` within the security limits in §7.9, selects a worksheet or table, maps columns, previews, and commits. `SpreadsheetTableReader` uses openpyxl and auto-detects the first header with at least three non-empty columns. Allow the user to choose the starting header row and combine two-row merged Excel headers. `WordTableReader` uses python-docx. Map code, title, direction number, executors, target value, unit, deadline, actual value, status text, and comment. Executors are department short names or names, or official names, separated by commas or semicolons. `ImportMapper` remembers the last mapping for a header signature.

`ImportPreview` shows parsed values and per-row validation errors, including unknown directions, departments or officials, bad numbers or dates, and duplicate codes within the file. Rows are marked create, update, or skip. Normalize status text such as «исполнено», «частично исполнено», «в работе», «не исполнено», «+», and «-». `ImportCommitter` creates or updates events and assignees in a transaction and creates the chosen period's report for rows with actual values or status. Apply imported statuses as ДСК through `ReportWorkflow`, with comment «Импорт», only if ДСК checks «Применить статусы из файла» in the preview. Preserve unconfirmed status text as executor comment. Treat «Не оценено» as no assessment and omit notes for an unchanged status. Recognize «Обмен» by its exact headers and match existing reports by plan ID, code, and period key. Skip unchanged exchange rows, and apply report edits through the existing workflow. The deadline columns hold the event deadline and the current effective report deadline. The report deadline is required. An unchanged value preserves the stored override. Changing it to the period deadline clears the override. A different valid date sets an override. Standard import requires an open period. Confirm execution status changes in the preview. Record applied statuses in status history and audit the import commit.

For «Обмен», the operator selects a plan validated on the server. The preview shows the plan title and ID, skips rows with a different plan ID, and binds the selection to its revision for commit. Standard import preview validates unmatched codes as new rows using workbook data. On soft deletion, move the code to the reserved `~archived:` namespace and keep the original in `archived_code`.

### 5.10 Administration («Администрирование»)

Admin can create and edit users, role, department, active state, position and phones, and send set-password links («Установить пароль»). Admin manages departments and important contacts. Admin and ДСК manage periods, including closing and reopening. Both can use the paginated, read-only audit log viewer with filters for user, action, and date. ДСК can also manage important numbers through contacts.

User audit changes record whether the mobile number changed. The ДСК audit view redacts historical mobile values without changing stored entries. Password-link jobs recheck the issuing administrator's permission at delivery. CLI bootstrap uses an explicit system origin.

### 5.11 Visual design and forms

Use a clean, calm institutional style with white cards on `slate-50`, navy `#1F3864` as primary and sidebar colour, and accent `#2E75B6`. Status colours are `emerald` for done, `amber` for partial, `sky` for in progress, `rose` for not done, and `slate` for unassessed. Directions use their database colours. Use template partials under `templates/components/` and inclusion tags in `apps/core/templatetags/ui.py` for `status_badge`, `direction_badge`, `deadline_badge`, `kpi_tile`, `filter_bar`, `empty_state`, and `card`. Support widths down to 375 px with an Alpine off-canvas mobile sidebar. Style the login page consistently with product name «СтратМонитор». Show inline validation errors in Russian on every form. Use a dedicated Django `Form` or `ModelForm` for each write action.

## 6. Notifications and scheduling

Use `apps/notifications/services.py::notify(users, kind, event, text, mail=bool, mandatory=bool)` to create recipient `Notification` rows and queue Django email when requested. Use Russian text and branded mail templates. The `Job` model in `apps/core/jobs.py` and `.venv/bin/python manage.py run_worker` implement a lightweight DB-backed queue for mail and exports. Work that depends on committed data is dispatched after commit. In tests, `JOBS_EAGER=True` runs eligible jobs inline when the commit callback executes. Use `captureOnCommitCallbacks(execute=True)` when a Django `TestCase` needs to exercise those callbacks. Previewing and committing imports above the 200-row threshold run in the dedicated `imports` queue.

- Report submitted goes to all ДСК users. Report returned goes to its executors who can edit. Status assigned goes to those editors and observers. A new chat message notifies event participants except the author through the database channel only, capped by a shared database bucket at one notification per event per recipient per 10 minutes. New assignments notify the new assignees' users during event creation or update. Deadline changes notify assignees' editors. Resolve department assignment recipients through the department heads and responsible staff and include assigned officials.
- `DeadlineLadder` runs in `manage.py deadline_reminders` daily at 09:00 Asia/Almaty. For every report yet to be submitted in an open period, remind responsible editors when days remaining to the effective deadline are 30, 14, 7, 3, 1, or 0. On overdue day 1 notify editors and the department head. On overdue day 3 also notify ДСК. Use `DeadlineReminder` and `OverdueEscalation` notifications. Deduplicate by `notification_logs` with kinds such as `d-7`, `overdue-1`, and `overdue-3`. Repeated runs must not send a logged kind again to that recipient for the report.
- `DigestBuilder` and `WeeklyDigest` run through `manage.py weekly_digest` on Mondays at 08:30 Asia/Almaty. Send a digest of outstanding overdue tasks and tasks due through the next 14 days only to users with matching open items.
- `manage.py personal_reminders` runs every five minutes and sends `PersonalEventReminder` once to the item's owner when `remind_at` is due. Record `reminded_at` to make repeats idempotent.
- The profile setting «Получать необязательные письма» controls optional email (`User.mail_optional`). Ladder notifications at one and zero days remaining and all overdue escalations are mandatory and ignore that opt-out.
- Link to the canonical [deployment crontab](../deploy/cron/stratmonitor) from the README and use Almaty civil time. An optional `manage.py run_scheduler` may loop and invoke those commands on schedule for installations without cron. Telegram is out of v1. Leave a `NotificationChannels` note in the README.

## 7. Security requirements

All 13 requirements are mandatory. Use Django's test runner with `.venv/bin/python manage.py test` and `JOBS_EAGER=True` in tests. Each requirement needs test coverage. Organize `test_*.py` under each app's `tests/` package and place cross-app IDOR, role, file, personal-event, and header tests in `apps/core/tests/security/` or a top-level `tests/security/` package. Share simple factory functions from `apps/core/tests/factories.py`. Use Django's runner and test helpers without pytest or factory_boy.

1. **Authorization.** Define model/action permissions in each app's `permissions.py`. Views check `authorize(user, perm, obj)` and role-specific routes use `@role_required("dsk", "admin")`, a narrower guard, or `RoleRequiredMixin` as appropriate. Apply feature-level role guards before scoped object lookup as described in §2.1. Test that a user from department A cannot read or modify department B's event, report, evidence, chat, or export. Test that nobody, including admin and ДСК, can read another user's personal event. Admin, database staff flags, and superusers have only their explicit application role permissions.
2. **Authentication.** Use Django email/password login with a database-backed limit of five failed attempts per minute per email and client IP. Apply a separate, configurable ceiling of `LOGIN_IP_FAILURE_LIMIT` failed attempts per minute per client IP (default 100). Successful logins do not consume either quota. Provide logout and no public registration. `EnsureUserIsActive` clears a deactivated user’s authenticated session on their next request, including when the Django backend already resolves `request.user` to anonymous. Configure `AUTH_PASSWORD_VALIDATORS` with minimum length 10 and a custom validator requiring letters and digits. Create admin-provisioned accounts with an unusable password and send a set-password link generated by Django's `PasswordResetTokenGenerator`. The provisioned user can set their first password through this flow. Enforce the same password validators on set and reset. Rotate the session key on login through Django's login flow (`cycle_key`), update `last_login_at`, and audit the login.
3. **Files.** Set `STORAGE_PRIVATE_ROOT = BASE_DIR / "storage" / "private"` outside public static and media locations, with no direct URL serving. Store evidence under `attachments/{report_id}/{uuid}.{ext}`. Allow only `pdf`, `doc`, `docx`, `xls`, `xlsx`, `jpg`, `jpeg`, and `png`, with a configurable 20 MB per-file limit. In `apps/reports/files.py`, sniff content and compare it to the extension without `python-magic`. Check PDF `%PDF-`, PNG and JPEG signatures, OLE2 CFB with matching Word or Excel streams for `.doc` or `.xls`, and ZIP members `[Content_Types].xml` and matching `word/` or `xl/` document parts for `.docx` or `.xlsx`. Reject invalid signatures, malformed required document structures, type mismatches, and macro-enabled files (including `vbaProject.bin` and legacy VBA project indicators). Store the detected MIME, byte size, and SHA-256. Only an authorized Django download view may return a file, using `FileResponse(as_attachment=True)`, a sanitized download filename, and `X-Content-Type-Options: nosniff`. Only report editors may soft-delete an attachment while its report is `draft` or `returned`. Deleted evidence is excluded from download and export.
4. **XSS.** Keep template autoescaping enabled for user data. Render chat as escaped text with line breaks (Django `linebreaksbr` with autoescape enabled, or equivalent). Never mark user input safe, disable autoescaping for it, or insert it as HTML from JavaScript. Transfer embedded page data with Django's `json_script` filter and parse it in bundled JavaScript. Dynamic JSON is served by authorized views.
5. **Mass assignment.** Use explicit allowed fields for every model write. Each write action has a dedicated `Form` or `ModelForm` with a field allowlist and permission check. Set actors, ownership, and server-controlled fields on the server. Only authorized admin actions may set a user's role, department, or active state.
6. **CSRF.** Enable Django's CSRF middleware and protect all forms with `{% csrf_token %}`. Include the CSRF token in applicable JavaScript requests. State-changing routes use `POST`, `PUT`, `PATCH`, or `DELETE`. GET requests are read-only.
7. **Security headers.** Register `apps/core/middleware.py::SecurityHeadersMiddleware` globally and configure Django's `SECURE_*` settings. The CSP is `default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'`. The standard Alpine bundle requires `'unsafe-eval'`. Use bundled first-party assets. Send `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Permissions-Policy: camera=(), microphone=(), geolocation=()`. Send HSTS only when `DEBUG=False` and the request is HTTPS. Use secure session and CSRF cookies in production over HTTPS.
8. **Rate limits.** Use shared database buckets in `apps/core/ratelimit.py`, for example `@rate_limit("uploads")`. Each bucket tracks units over a rolling window across web workers. HTTP quota denials return 429 with a Russian message. Login has separate failed-attempt buckets (§7.2).

   | Bucket | Identity | Units per window |
   | --- | --- | --- |
   | Evidence uploads | User | 30 files per 60 seconds, charged by the number attached to the request |
   | Chat posts | User | 20 POST requests per 60 seconds |
   | Exports | User | 5 POST requests per 60 seconds, shared by generation and regeneration |
   | Imports | User | 5 POST requests per 60 seconds, shared by upload, mapping, preview generation and apply |
   | Import mapping reads | User | 5 GET or HEAD requests per 60 seconds, in a separate bucket |
   | Administrator password-link issuance | Administrator | 5 POST requests per 60 seconds across target accounts |
   | Self-service password-link request | Client IP | 5 POST requests per 60 seconds |
   | Password-link redemption | Client IP | 5 POST requests per 60 seconds in its own bucket |
   | Chat database notifications | Event and recipient | 1 notification per 600 seconds |
9. **Spreadsheet injection and import limits.** Route all exported text cells through `SafeCell`. When a cell starts with `=`, `+`, `-`, `@`, a tab, or a carriage return, escape with a leading apostrophe and write it as an explicit string, with equivalent safe escaping for any CSV output. Only `.xlsx` and `.docx` imports are allowed. Check extension against the content as in §7.3, cap input at 10 MB and 5,000 rows, and trim values. Read files with openpyxl and python-docx without executing macros or formulas.
10. **ZIP export.** Build archives in a temporary directory. Normalize source labels with NFKC, replace characters outside the permitted component alphabet with underscores, trim surrounding spaces and periods, and truncate by UTF-8 byte length. Empty normalized labels become `_`. Final names use relative paths without traversal components. Only the builder inserts directory separators. Resolve collisions case-insensitively with event or attachment IDs. Enforce the configured total size cap of 2 GiB and report a clear error on overflow.
11. **Audit.** Append audit records for login, user and role changes, event CRUD, assignee, observer, and deadline changes, report submissions and returns, status assignments and changes, file uploads and deletions, exports, import commits, and period closing and reopening. Record actor, action, subject, changes, IP, user agent, and timestamp. The audit log is append-only and the authorized viewer is read-only.
12. **Production configuration.** Document `DEBUG=False`, HTTPS, `SESSION_COOKIE_SECURE=True`, `CSRF_COOKIE_SECURE=True`, and HSTS on production HTTPS in the README. Use database sessions (`django.contrib.sessions.backends.db`), `SESSION_COOKIE_HTTPONLY=True`, and `SESSION_COOKIE_SAMESITE="Lax"`. The browser holds a session identifier and session data stay in the DB. Document PostgreSQL, Gunicorn installation on the server (`pip install gunicorn`, outside the pinned project environment), nginx serving only collected static files under `static/`, the worker (`manage.py run_worker` under systemd), cron for the scheduled commands, daily DB and private storage backups with 30-day default retention and a quarterly restore drill, and hosting inside Kazakhstan (Закон РК «О персональных данных и их защите»). nginx must never serve `storage/`.
13. **Secrets.** Keep `.env` and all real secrets out of the repository. Document the required settings with placeholders in `.env.example`.

## 8. Demo data

`.venv/bin/python manage.py seed_demo` creates a realistic Russian university dataset. It refuses to run unless `DEBUG=True` or the caller explicitly supplies `--force`. Normal migrations and deployment never create demo users. Use `Password123` only for demo accounts and print the demo credentials when running the command.

- One 2025–2029 plan and five directions, for example «Качество образования», «Научная деятельность и инновации», «Интернационализация», «Цифровая трансформация», and «Кадровый потенциал и устойчивое развитие».
- Twelve departments and users for all six roles, including `dsk@stratmonitor.test`, `admin@stratmonitor.test`, `rector@stratmonitor.test`, `leader@stratmonitor.test`, `head.science@stratmonitor.test`, and `staff.science@stratmonitor.test`.
- Approximately 40 events with mixed target types and executors, both reporting periods for each of 2026 and 2027, reports in every workflow state and execution status, a few generated small PDFs saved through the attachment storage service, chat messages, personal events, and notifications.

To check a fresh local demo database, run `.venv/bin/python manage.py migrate && .venv/bin/python manage.py seed_demo --reset` against the local SQLite database.
