Findings from manual browser walk-through (Claude), round 5:
M1 (P0) DSK review screen (event report tab, #review) does not show the evidence files of the submission under review;
   they are only on the «Документы» tab. Show the current submission's files (name, size, version, download link,
   uploaded by/at) inside the report card for every role that can see the report, and for the executor with remove
   buttons while draft/returned. Same in the review queue: a file count column.
M2 (P1) Dashboard KPI «Просрочено» shows 0 for the current period while «Горящие сроки» on the same page lists six
   overdue reports of the previous period (staff.science, 2026 II selected by default). Either the KPI counts overdue
   obligations across all open windows (consistent with «Горящие сроки», preferred) or the label states the scope
   («Просрочено в выбранном периоде») and a second figure shows earlier-period overdue. They must not contradict.
M3 (P1) No self-service «Забыли пароль?» on the login page, although SPEC §7.8 rate-limits password-reset requests.
   Add request form (email) -> always the same neutral Russian message (no account enumeration) -> email with
   set-password link (existing PasswordSetupView/credential versioning), rate-limited 5/min, audited.
M4 (P1) Period naming inconsistent: UI «2026 · Первый период», DOCX «I полугодие 2026». Use one label everywhere
   (UI, filters, exports, emails): «I полугодие 2026» / «II полугодие 2026».
M5 (P1) Status labels inconsistent: dashboard filter, charts and badges show «ИСПОЛНЕНО», «ЧАСТИЧНО ИСПОЛНЕНО»,
   «В РАБОТЕ», «НЕ ИСПОЛНЕНО» (caps) next to «Не оценено». If the super prompt mandates caps for the four statuses keep
   caps in badges but make «НЕ ОЦЕНЕНО» consistent; otherwise sentence case everywhere. Check the super prompt and
   decide consistently across UI, DOCX, XLSX.
M6 (P2) DSK status choice uses radio inputs styled as squares (look like checkboxes). Make them look like radios
   (round) or segmented buttons with visible selected state and keyboard focus.
M7 (P2) Staff home on mobile: the first screen is a 7-field filter form; staff need «что сдать». For staff/head show a
   «Мои задачи» summary block (count to fill / returned / overdue with link) above the filters, and collapse filters
   into a «Фильтры» disclosure on small screens for all roles.
M8 (P2) After submitting from «Мои задачи», the back link says «← Мероприятия»; preserve origin (from=) for tasks too.
M9 (P2) seed_demo: reports are recorded as submitted by the ДСК user (Бекенова) instead of the responsible staff
   member, and some reports for future periods (2027) are already submitted on today's date. Seed must use the
   responsible executor as submitter and only submit reports for periods that have started.
M10 (P2) Review queue: add columns/badges «Повторно» for resubmissions, report deadline with overdue marker, and days
   waiting in queue; default sort oldest first.
M11 (P2) Assignment role badges inconsistent: «Главный исполнитель» is a pill, «Соисполнитель» plain text.
