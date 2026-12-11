Read AGENTS.md, docs/SPEC.md and docs/reference/STRATMONITOR_SUPER_PROMPT.md first. REVIEW ONLY: do not modify
tracked files (scratch only under .codex-out/r5-ux/). You cannot use a browser: use the Django test client against a
seeded DB (seed_demo) to render pages, and read templates/JS/CSS.
Goal: USABILITY AND ACCESSIBILITY for real university users (many not tech-savvy, often on phones), per role:
staff (fill and submit a report with evidence, see what is due, fix a returned report), head of department (see
department progress, reassign, see who is late), ДСК (review queue, return with comment, set status, extend
deadline, export, import), leadership/rector (dashboard, drill down), admin (users, periods, settings).
For each journey count clicks/screens, find dead ends, missing empty states, unclear Russian wording, inconsistent
terminology, missing confirmation or success messages, lost form data on validation error, files lost on validation
error, error messages without guidance, missing breadcrumbs/back links, pagination losing filters.
Accessibility (WCAG 2.1 AA): labels for every input, error association (aria-describedby), focus management after
HTMX/Alpine updates, keyboard access for menus/dialogs/tabs, colour contrast of the navy palette and status badges
(compute ratios from CSS), status conveyed not only by colour, html lang="ru", page titles, heading order, skip link,
table headers/scope, touch target size on mobile, zoom 200%.
Also: Russian typography (ё, «ёлочки», non-breaking spaces before units/after numbers, date and number formats),
consistent capitalisation.
Output: prioritised list (P0 blocks a journey / P1 painful / P2 polish) with template/file:line and the exact change.
Reply <=90 lines.
