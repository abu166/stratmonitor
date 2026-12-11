import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.test import SimpleTestCase

from apps.core.middleware import SecurityHeadersMiddleware


class DeploymentFilesTests(SimpleTestCase):
    def test_nginx_serves_static_only_and_applies_header_policy_on_failures(self):
        config = (settings.BASE_DIR / "deploy/nginx/stratmonitor.conf").read_text()
        for name, value in SecurityHeadersMiddleware.headers.items():
            self.assertRegex(config, rf'add_header {re.escape(name)} "?{re.escape(value)}"? always;')
            self.assertIn(f"proxy_hide_header {name};", config)
        self.assertIn('add_header Strict-Transport-Security "max-age=31536000" always;', config)
        self.assertEqual(re.findall(r"^\s*alias (.+?);", config, flags=re.MULTILINE),
                         ["/srv/stratmonitor/staticfiles/"])
        self.assertIn("location = /storage { return 403; }", config)
        self.assertIn("location ^~ /storage/ { return 403; }", config)
        self.assertRegex(config, r"location / \{\s*proxy_pass http://127.0.0.1:8000;\s*\}")
        self.assertNotRegex(config, r"(?m)^\s*root\s")
        self.assertIn("return 308 https://monitor.example.kz$request_uri;", config)
        self.assertIn("client_max_body_size 64m;", config)
        self.assertIn("proxy_set_header X-Forwarded-Proto https;", config)
        self.assertIn("proxy_set_header X-Real-IP $remote_addr;", config)
        self.assertIn("proxy_set_header X-Forwarded-For $remote_addr;", config)
        self.assertRegex(config, r"location \^~ /accounts/set-password/ \{\s*access_log off;")
        self.assertNotRegex(config, r"\$(request_uri|request|remote_addr)\b[^;]*';")

    def test_units_and_cron_use_the_dedicated_account_and_shared_environment(self):
        deploy = settings.BASE_DIR / "deploy"
        for service in ("web", "worker", "exports", "imports"):
            with self.subTest(service=service):
                config = (deploy / f"systemd/stratmonitor-{service}.service").read_text()
                self.assertIn("User=stratmonitor", config)
                self.assertIn("UMask=0077", config)
                self.assertIn("EnvironmentFile=/etc/stratmonitor/stratmonitor.env", config)
                self.assertIn("StandardOutput=journal", config)
                self.assertIn("ExecStartPre=/srv/stratmonitor/.venv/bin/python manage.py preflight", config)
                self.assertIn({
                    "web": "ExecStart=/srv/stratmonitor/.venv/bin/gunicorn --config /srv/stratmonitor/deploy/gunicorn.conf.py config.wsgi:application",
                    "worker": "ExecStart=/srv/stratmonitor/.venv/bin/python manage.py run_worker --queue mail",
                    "exports": "ExecStart=/srv/stratmonitor/.venv/bin/python manage.py run_worker --queue exports",
                    "imports": "ExecStart=/srv/stratmonitor/.venv/bin/python manage.py run_worker --queue imports",
                }[service], config)
        cron = (deploy / "cron/stratmonitor").read_text().splitlines()
        self.assertIn("TZ=Asia/Almaty", cron)
        self.assertIn("CRON_TZ=Asia/Almaty", cron)
        for schedule, command in (
            ("0 9 * * *", "deadline_reminders"), ("*/5 * * * *", "personal_reminders"),
            ("30 8 * * 1", "weekly_digest"), ("20 2 * * *", "cleanup_data"), ("45 2 * * *", "clearsessions"),
        ):
            self.assertIn(f"{schedule} stratmonitor /srv/stratmonitor/deploy/bin/scheduled {command}", cron)
        self.assertIn("10 3 * * * root /srv/stratmonitor/deploy/backup/stratmonitor-backup.sh", cron)
        self.assertIn("flock -n 8", (deploy / "bin/scheduled").read_text())


class BackupScriptTests(SimpleTestCase):
    def setUp(self):
        for binary in ("bash", "sha256sum", "tar", "cmp"):
            if not shutil.which(binary):
                self.skipTest(f"{binary} unavailable")
        self.root = Path(self.enterContext(TemporaryDirectory()))
        shutil.copytree(settings.BASE_DIR / "deploy", self.root / "deploy")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.backups = self.root / "backups"
        self.drill = self.root / "drill"
        self.drill.mkdir()
        self.lock = self.root / "locks"
        self.lock.mkdir()
        self.deployment_env = self.root / "production.env"
        self.restore_env = self.root / "restore.env"
        self.password = 'fixture $(false) literal'
        self.deployment_env.write_text(
            f'POSTGRES_DB=active_db\nPOSTGRES_USER=fixture\nPOSTGRES_PASSWORD=\'{self.password}\'\n'
            f'BACKUP_DIR={self.backups}\nBACKUP_RETENTION_DAYS=1\n'
        )
        self.write_restore_config("drill_restore")
        self.fake("flock", 'printf "locked\\n" >> "$TRACE"')
        self.fake("systemctl", 'printf "%s\\n" "$*" >> "$TRACE"')
        self.fake("pg_dump", '''
[[ $1 == -Fc && $2 == -f && $PGDATABASE == active_db ]] || exit 2
[[ $PGPASSWORD == "$EXPECTED_PASSWORD" ]] || exit 2
printf "fixture dump" > "$3"
exit "${DUMP_RESULT:-0}"
''')
        self.fake("pg_restore", '''
printf "%s\\n" "$@" > "$RESTORE_ARGV"
[[ $PGDATABASE == drill_restore && $PGUSER == fixture && $PGHOST == restore.example && $PGPORT == 5543 ]] || exit 2
database=
while (( $# )); do
    case $1 in
        --dbname=*) database=${1#*=} ;;
        --dbname|-d) shift; database=$1 ;;
    esac
    shift
done
[[ $database == drill_restore ]] || exit 2
printf "restored\\n" >> "$TRACE"
exit "${RESTORE_RESULT:-0}"
''')
        source = self.root / "storage/private/attachments"
        source.mkdir(parents=True)
        (source / "evidence.pdf").write_text("fixture evidence")
        self.trace = self.root / "trace"

    def write_restore_config(self, name):
        self.restore_env.write_text(
            f"POSTGRES_DB={name}\nPOSTGRES_USER=fixture\nPOSTGRES_HOST=restore.example\nPOSTGRES_PORT=5543\n"
            f"RESTORE_STORAGE_DIR={self.drill}/storage\n"
        )

    def fake(self, name, contents):
        path = self.bin / name
        path.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + contents + "\n")
        path.chmod(0o700)

    def run_script(self, kind, *args, **extra):
        environment_file = self.restore_env if kind == "restore" else self.deployment_env
        return subprocess.run(
            [shutil.which("bash"), str(self.root / f"deploy/backup/stratmonitor-{kind}.sh"), *args],
            env=os.environ | {
                "STRATMONITOR_ENV_FILE": str(environment_file), "STRATMONITOR_LOCK_DIR": str(self.lock),
                "PATH": f"{self.bin}:{os.environ['PATH']}", "TRACE": str(self.trace),
                "EXPECTED_PASSWORD": self.password, "RESTORE_ARGV": str(self.root / "restore-argv"), **extra,
            }, capture_output=True, text=True, timeout=10,
        )

    def make_pair(self):
        result = self.run_script("backup")
        self.assertEqual(result.returncode, 0, result.stderr)
        pair, = self.backups.iterdir()
        self.assertRegex(pair.name, r"^\d{8}T\d{6}Z$")
        self.assertEqual({item.name for item in pair.iterdir()}, {"database.dump", "private.tar.gz", "SHA256SUMS"})
        return pair

    def test_backup_pairs_and_prunes_then_restore_verifies_and_sets_private_modes(self):
        old = self.backups / "20200101T000000Z"
        old.mkdir(parents=True)
        os.utime(old, (1577836800, 1577836800))
        pair = self.make_pair()
        self.assertFalse(old.exists())
        self.assertIn("stop stratmonitor-web.service stratmonitor-worker.service stratmonitor-exports.service stratmonitor-imports.service", self.trace.read_text())
        self.assertIn("start stratmonitor-web.service stratmonitor-worker.service stratmonitor-exports.service stratmonitor-imports.service", self.trace.read_text())
        result = self.run_script("restore", str(pair))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "restore-argv").read_text().splitlines(), [
            "--dbname=drill_restore", "--single-transaction", "--exit-on-error", "--no-owner",
            "--no-privileges", str(pair / "database.dump"),
        ])
        evidence = self.drill / "storage/private/attachments/evidence.pdf"
        self.assertEqual(evidence.read_text(), "fixture evidence")
        self.assertEqual(evidence.stat().st_mode & 0o777, 0o600)
        self.assertEqual(evidence.parent.stat().st_mode & 0o777, 0o700)
        self.assertNotEqual(self.run_script("restore", str(pair)).returncode, 0)

    def test_failed_dump_restarts_services_without_publishing_partial_pair(self):
        result = self.run_script("backup", DUMP_RESULT="3")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Backup failed", result.stderr)
        self.assertFalse(list(self.backups.iterdir()))
        self.assertIn("start stratmonitor-web.service stratmonitor-worker.service stratmonitor-exports.service stratmonitor-imports.service", self.trace.read_text())

    def test_restore_rejects_production_target_and_corruption_and_cleans_failed_attempt(self):
        pair = self.make_pair()
        self.write_restore_config("active_db")
        self.assertNotEqual(self.run_script("restore", str(pair)).returncode, 0)
        self.assertFalse((self.root / "restore-argv").exists())
        self.write_restore_config("drill_restore")
        self.assertNotEqual(self.run_script("restore", str(pair), RESTORE_RESULT="3").returncode, 0)
        self.assertFalse((self.drill / "storage").exists())
        (pair / "private.tar.gz").write_text("corrupted")
        self.assertNotEqual(self.run_script("restore", str(pair)).returncode, 0)
        self.assertFalse((self.drill / "storage").exists())
