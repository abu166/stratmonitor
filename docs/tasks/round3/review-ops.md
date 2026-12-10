Read AGENTS.md and docs/SPEC.md first. READ-ONLY review: do not modify any file.
Goal: PRODUCTION READINESS review for a university deployment in Kazakhstan (Ubuntu server, nginx,
gunicorn, PostgreSQL, systemd, cron, SMTP relay). Check README, .env.example, config/settings.py,
management commands, job worker, scheduler, logging, static files, migrations, email templates.
Look for: missing deploy artefacts (systemd units for gunicorn/worker/scheduler, nginx site config
with private storage NOT served, security headers consistency, upload size limit `client_max_body_size`,
timeouts), logging config (structured logs to stdout/journald, no PII/secrets in logs, mail failures
logged), a health-check endpoint, error reporting, `collectstatic` + ManifestStaticFilesStorage cache
busting, gunicorn not in requirements (documented?), backup/restore script for PostgreSQL + private
storage with retention and a documented restore drill, data retention for audit/notifications/jobs/
exports (cleanup command), migrations safety on PostgreSQL (locking, long migrations), timezone and
locale on the server, email templates (HTML + text, Russian, links use PUBLIC_BASE_URL, unsubscribe
for optional mail), first-run bootstrap (create first admin without seed_demo: a management command),
user offboarding, password policy, session expiry/idle timeout, CSP in production, ALLOWED_HOSTS /
CSRF_TRUSTED_ORIGINS / proxy headers, file permissions of storage/private, monitoring of the job queue
(stuck/failed jobs), and anything an IT admin would trip over on day one.
Output a prioritised list of concrete gaps with file:line or "missing", and exactly what to add.
Final reply <=80 lines.
