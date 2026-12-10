Read AGENTS.md and docs/SPEC.md first and follow them strictly. Do not git commit/push. Do not launch a browser. At the end reply in <=40 lines: status, files changed, test summary, npm run build result, anything not done.

TASK — Round 2, fix run C: UX, accessibility, Russian UI. Evidence in `.codex-out/r2-spec.md` and
`.codex-out/r2-ux.md` (runs A and B already landed — read the current code first). Add rendered-route
tests for each behaviour change.

1. Selected period is preserved: event-list row links carry the period; every event-card tab keeps
   `?period=`; back link returns to the originating list/review filters; notifications link to the exact
   report period; personal reminders link to the personal event (r2-spec, r2-ux).
2. Russian decimal input «12,5» / «1 250 000,50» accepted in report and event forms (localized fields).
3. Confirmation step (Alpine dialog or dedicated confirm page, still POST-only and CSRF) for deleting an
   event, evidence file (name + version), personal event, user, department, contact, and for closing /
   reopening a period; success flashes after each.
4. ДСК review panel: status and return forms use distinct prefixes (unique ids/labels) in GET and POST;
   workflow/validation errors re-render the bound form with inline Russian errors instead of redirecting
   and discarding input (r2-ux).
5. Russian error templates 400, 403, 404, 500 and CSRF failure (`CSRF_FAILURE_VIEW`), in the app layout
   style, keeping status codes; tests for each.
6. Audit viewer and event «Журнал»: Russian labels for actions, field names and enum values (no raw
   English keys). Role label «Должностное лицо (ректор, проректор)».
7. «Документы» tab: group each file name's version chain within its period (latest first, older versions
   collapsible), per-version download/delete kept.
8. Contacts: departments show the recorded head with «неактивен» label when inactive; inactive
   departments shown with a label in the department tab (staff tab stays active-only).
9. Accessibility: mobile off-canvas sidebar makes the background inert, traps focus, Escape closes and
   restores focus; higher-contrast focus ring on the navy sidebar (≥3:1); bell and profile disclosures
   are mutually exclusive, Escape closes them and returns focus; explicit `type` on all buttons;
   deadline badge has a text equivalent («Просрочено», «Сегодня», «через N дн.»); calendar entries
   include the status label; `overflow-wrap:anywhere` for long titles/notes; heading flex child min-w-0.
10. Dashboard: keyed legend for the status doughnut; an accessible data table / list of links under each
    chart for keyboard drill-down (status, direction, department, period); empty state when the
    timeline has no assessed values; empty state for desktop calendar months; deleting a personal event
    returns to its month with a flash.
11. System settings screen (admin only) for non-secret editable settings stored in DB with config
    defaults: organisation name shown in the layout, partial weight for the execution index, optional
    mail on/off default, max upload MB (≤ config hard limit). Audited. Used by the app at runtime.
12. Use the `card` component where cards are repeated (or remove it if unused after refactor).

Finish: `.venv/bin/python manage.py test` green, `npm run build` OK, `makemigrations --check` clean,
`migrate` + `seed_demo --reset` working on a fresh SQLite DB.
