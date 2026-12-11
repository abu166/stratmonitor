Read AGENTS.md and docs/SPEC.md first, then .codex-out/r5-code.md (P2, P3 items 5–17) and
.codex-out/r5-code/docs-drift.md. Do not git commit/push. Do not launch a browser.
Implement the "Auto" items: 5 split hotspot functions; 6 consolidate repeated rules into obligations.py and shared
export data methods (keep behaviour identical: existing tests must pass unchanged except where they reference
removed private helpers); 7 helper renames/contracts; 8 settings for policy values (STRATMONITOR dict); 9 remove the
verified dead code; 12–13 docs fixes; 15 test fixture cost reduction (keep all assertions); 16 requirements-dev.txt
(-r requirements.txt, ruff pinned to the version you can verify or a recent stable, coverage==7.18.0);
17 add .github/workflows/ci.yml (SQLite job: ruff + tests + npm ci && npm run build + makemigrations --check;
PostgreSQL 17 service job) and a ruff config in pyproject.toml with E,F,W,B,UP,SIM,DJ,PERF,RUF (ignore E501 for now);
make the code pass that ruff config if ruff is available offline in .venv, otherwise fix what the AST scan found and
note it. For 14 (decisions): update SPEC/README/AGENTS to describe what the code actually does (DB-backed rate limit
buckets, DB overrides for settings, ZIP name normalisation, role-guard precedence) — do not change behaviour.
Items 10–11: add a «Миграции на большой базе» section to README with the rules (batched resumable backfills,
CONCURRENTLY indexes for big tables, rehearse on a copy); do not rewrite released migrations.
Finish: tests green, makemigrations --check clean, npm run build OK. Reply <=30 lines.
