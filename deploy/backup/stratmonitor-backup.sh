#!/usr/bin/env bash
set -euo pipefail
umask 0077

app_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
source "$app_dir/deploy/bin/environment.sh"
env_file=${STRATMONITOR_ENV_FILE:-/etc/stratmonitor/stratmonitor.env}
# Match the cron wrapper, which takes its lock before reading EnvironmentFile.
lock_dir=${STRATMONITOR_LOCK_DIR:-/var/lib/stratmonitor/locks}
load_environment_file "$env_file"
source "$app_dir/deploy/backup/postgres.sh"

backup_dir=${BACKUP_DIR:-/var/backups/stratmonitor}
retention=${BACKUP_RETENTION_DAYS:-30}
[[ $retention =~ ^[1-9][0-9]*$ ]] || exit 2
mkdir -p -m 0700 -- "$backup_dir"
chmod -- 0700 "$backup_dir"

exec 9>"$lock_dir/writers.lock"
flock -x 9
timestamp=$(date -u +%Y%m%dT%H%M%SZ)
staging=$(mktemp -d "$backup_dir/.pending.$timestamp.XXXXXXXX")
active=()
finish() {
    local result=$?
    trap - EXIT
    rm -rf -- "$staging" || result=1
    if (( ${#active[@]} )); then
        systemctl start "${active[@]}" || result=1
    fi
    if (( result )); then
        printf 'Backup failed %s\n' "$timestamp" >&2
    fi
    exit "$result"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
units=(stratmonitor-web.service stratmonitor-worker.service stratmonitor-exports.service stratmonitor-imports.service)
for unit in "${units[@]}"; do
    if systemctl is-active --quiet "$unit"; then active+=("$unit"); fi
done
if (( ${#active[@]} )); then systemctl stop "${active[@]}"; fi

pg_dump -Fc -f "$staging/database.dump"
tar -C "$app_dir/storage" -czf "$staging/private.tar.gz" private
(
    cd -- "$staging"
    sha256sum database.dump private.tar.gz > SHA256SUMS
    sha256sum database.dump private.tar.gz | cmp -s SHA256SUMS -
)
destination=$backup_dir/$timestamp
[[ ! -e $destination && ! -L $destination ]]
mv -- "$staging" "$destination"
find "$backup_dir" -mindepth 1 -maxdepth 1 -type d \
    -name '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z' \
    -mmin "+$((retention * 1440))" -exec rm -rf -- {} +
printf 'Backup complete %s\n' "$timestamp"
