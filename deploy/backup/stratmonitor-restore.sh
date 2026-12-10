#!/usr/bin/env bash
set -euo pipefail
umask 0077

if (( $# != 1 )); then
    printf 'Usage: STRATMONITOR_ENV_FILE=/path/to/drill.env %s BACKUP_PAIR\n' "$0" >&2
    exit 2
fi
pair=$(cd -- "$1" && pwd)
app_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
source "$app_dir/deploy/bin/environment.sh"
load_environment_file "${STRATMONITOR_ENV_FILE:?Use the isolated restore EnvironmentFile}"
source "$app_dir/deploy/backup/postgres.sh"
target=${RESTORE_STORAGE_DIR:?Set RESTORE_STORAGE_DIR in the isolated EnvironmentFile}
if [[ ! $PGDATABASE =~ _restore(_[a-zA-Z0-9]+)?$ || $target != /* || ${target##*/} != storage ]]; then
    printf 'Use an isolated *_restore database and an absolute target ending in /storage.\n' >&2
    exit 2
fi
(
    cd -- "$pair"
    if ! sha256sum database.dump private.tar.gz | cmp -s SHA256SUMS -; then
        printf 'Backup checksum verification failed.\n' >&2
        exit 1
    fi
)
# mkdir without -p claims a new destination and refuses any existing path.
mkdir -m 0700 -- "$target"
finished=false
trap 'if [[ $finished == false ]]; then rm -rf -- "$target"; fi' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
tar --extract --gzip --file="$pair/private.tar.gz" --directory="$target" --no-same-owner --no-same-permissions
[[ -d $target/private && ! -L $target/private ]]
[[ -z $(find "$target" ! -type d ! -type f -print -quit) ]]
find "$target" -type d -exec chmod -- 0700 {} +
find "$target" -type f -exec chmod -- 0600 {} +
pg_restore --dbname="$PGDATABASE" --single-transaction --exit-on-error --no-owner --no-privileges "$pair/database.dump"
finished=true
printf 'Restore complete.\n'
