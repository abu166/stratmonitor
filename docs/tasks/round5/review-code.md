Read AGENTS.md and docs/SPEC.md first. REVIEW ONLY: do not modify tracked files (scratch only under .codex-out/r5-code/).
Goal: CODE HEALTH AND MAINTAINABILITY so a small university IT team can own this after handover.
Run (install into .venv only if allowed offline; otherwise reason from code): ruff check with a reasonable rule set
(E,F,W,B,UP,SIM,DJ,PERF,RUF), vulture-style dead code search (manual grep is fine), cyclomatic complexity hot spots
(functions > 60 lines or deeply nested), duplicated logic (status/obligation/period computations, permission checks,
Excel/DOCX builders, rate limit wrappers), places that bypass the central helpers (visible_to, authorize, lock helper,
revision check, SafeCell, audit append), inconsistent naming, magic numbers that should be settings, migrations
that are slow/unsafe on a large PostgreSQL table (data migrations without batching, adding indexes without
CONCURRENTLY on big tables — note only), test suite structure (slow tests, duplicated fixtures, missing factories),
docs drift: README/AGENTS.md/SPEC.md vs actual commands, settings and behaviour (list every mismatch).
Also check that `pip install -r requirements.txt` pins are complete (gunicorn? coverage dev?) and a requirements-dev
file exists, and that a CI config would be easy (propose .github/workflows/ci.yml content: SQLite + PostgreSQL
service, npm build, makemigrations --check, ruff).
Output: prioritised list with file:line and exact change; mark items safe for automated refactor vs needs human
decision. Reply <=80 lines.
