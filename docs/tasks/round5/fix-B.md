Read AGENTS.md, docs/SPEC.md and docs/reference/STRATMONITOR_SUPER_PROMPT.md first, then .codex-out/r5-manual.md
(manual browser findings M1–M11, all must be fixed) and .codex-out/r5-ux.md (P0, P1, P1 accessibility, P2).
Do not git commit/push. Do not launch a browser. UI in Russian, code in English.
Implement:
- All of M1–M11. For M3 (forgot password) follow SPEC rate limit and credential versioning; neutral message
  «Если адрес зарегистрирован, мы отправили на него ссылку для установки пароля.». For M4 period naming: pick one
  label from SPEC/super prompt semantics (if periods are cumulative windows, e.g. I = январь–сентябрь, say so with
  dates) and use it identically in UI, filters, emails, XLSX, DOCX; show date range and «Приём открыт/закрыт/начнётся»
  where periods are listed. For M5 keep the four execution statuses in capitals as SPEC requires, and render the
  no-assessment state consistently («Не оценено», neutral badge) everywhere.
- UX review P0 (re-generate preview after conflict using the stored file) and every P1 item (keep files on validation
  error as draft attachments with per-file errors; 413 page with link back; conflict screen showing user's input vs
  current with «Перенести мои изменения»; attached documents list on report card with submit explanation;
  drill-down uses same selection rules as dashboard; department overdue count links + responsible column + change
  responsible link; «Сдан в срок/с опозданием» vs «Просрочено» badges and separate «Срок мероприятия»/«Сдать отчёт
  до»; origin-preserving back links; review feedback messages and empty-filter state; export queued message + retry;
  import summary «Будет применено N, пропущено M» with errors-only view and real applied counts; 429 page with
  Retry-After wording; import wait page live region without full reload; admin department-change guidance and
  confirmations for «Завершить все сеансы» / resend link).
- Accessibility: skip link, focus to error summary after failed POST, fieldset/legend+aria for status radios, no
  duplicate id="None", opaque control borders (slate-500), chart segment separators, table scope attributes and
  focusable named scroll regions, 44×44 touch targets for primary mobile actions/tabs/radios, bell focus return.
- P2 typography: non-breaking spaces before units/%, Russian plural forms helper (дня/дней), «ёлочки», page titles
  with event name and tab, aria-current in admin nav, «Результат импорта» heading after apply.
- seed_demo fixes (M9): submitter = responsible executor; no submissions for periods not yet started.
Add/adjust tests (Django test client) for each journey change. Finish: tests green, makemigrations --check clean,
npm run build OK. Reply <=40 lines.
