Read AGENTS.md and docs/SPEC.md first and follow them strictly. Do not git commit/push. Do not launch a browser. At the end reply in <=40 lines: status, files changed, test summary, npm run build result, anything not done.

TASK — Round 3, fix run B: production readiness. Evidence: `.codex-out/r3-ops.md` (items 1–15+).
No new Python/npm packages (gunicorn stays documented as a server-side install). Tests for every new
command/endpoint/behaviour.

1. `manage.py bootstrap_admin --email ... [--name ...]`: creates the first active `admin` user, refuses if
   any active admin exists or the email exists, sends/prints a one-time set-password link (no password on
   the command line), audited.
2. `deploy/` folder: systemd units `stratmonitor-web.service` (gunicorn), `stratmonitor-worker.service`
   (run_worker), `stratmonitor-scheduler.service` + timers OR `deploy/cron/stratmonitor` with flock per
   command and `TZ=Asia/Almaty`; `deploy/nginx/stratmonitor.conf` (HTTPS, HSTS, static only from
   STATIC_ROOT, `storage/` never served, client_max_body_size aligned with the per-request upload limit,
   timeouts, security headers with `always` for nginx-owned responses, access_log redaction/off for
   `/accounts/set-password/`); `UMask=0077`, dedicated user, EnvironmentFile; README install section that
   references these files step by step.
3. `manage.py preflight` (and run it inside `check --deploy` via a system check if feasible): validates
   PUBLIC_BASE_URL is https and matches ALLOWED_HOSTS/CSRF_TRUSTED_ORIGINS, email settings present,
   storage/private exists and is writable with 0700, PostgreSQL used, secret strength, DEBUG off.
4. Backup/restore: `deploy/backup/stratmonitor-backup.sh` (pg_dump -Fc + tar of storage/private, paired
   timestamp, retention N days, checksum) and `stratmonitor-restore.sh` with a documented restore drill
   in README. Shell scripts must be `set -euo pipefail`, no secrets inline (read EnvironmentFile).
5. Logging: LOGGING config with structured single-line logs to stdout (journald), request id middleware
   (X-Request-ID echoed), worker job logs (job id, kind, duration, outcome), redact tokens/passwords/
   set-password paths; mail failures logged at ERROR.
6. Health: `/healthz` (liveness, no DB) and `/readyz` (bounded DB probe, generic 503), excluded from
   auth and rate limits, no information leak; `manage.py queue_status [--json]` (due depth, oldest due,
   expired leases, failed in last 24h) with non-zero exit on unhealthy for monitoring.
7. Upload limits: per-request file count and total bytes limit (settings + UI hint), aligned with nginx
   and DATA_UPLOAD_MAX_MEMORY_SIZE / FILE_UPLOAD_MAX_MEMORY_SIZE; Russian errors.
8. Private files created with 0600 and directories 0700 regardless of umask (evidence, imports, exports).
9. Optional mail: Russian «Настроить уведомления» link (PUBLIC_BASE_URL + profile preferences) in
   optional notification emails (HTML + text).
10. Retention: `manage.py cleanup_data [--dry-run]` with configurable TTLs (exports files+rows, import
    artifacts, read notifications, terminal jobs, notification logs) in batches; never touches audit
    logs, reports, attachments. Add to cron/timers. Record job completion time if missing.
11. Static: ManifestStaticFilesStorage in production; README release order (`npm ci → npm run build →
    collectstatic → migrate → restart`), pinned Node major in package.json engines.
12. Migration safety notes for PostgreSQL in README (backup before migrate, maintenance window for data
    migrations); split any migration that mixes schema changes and large backfills only if safe to do
    so without changing the final schema.
13. Session policy: SESSION_COOKIE_AGE / idle timeout configurable (default 8h absolute, 1h idle with
    sliding expiry), documented.

Finish: `.venv/bin/python manage.py test` green, `npm run build` OK, `makemigrations --check` clean,
`check --deploy` with production env OK, `migrate` + `seed_demo --reset` working on a fresh SQLite DB.
