#!/bin/sh
set -eu

: "${POSTGRES_HOST:?POSTGRES_HOST is required}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${POSTGRES_BACKUP_USER:?POSTGRES_BACKUP_USER is required}"
: "${POSTGRES_BACKUP_PGPASS_FILE:?POSTGRES_BACKUP_PGPASS_FILE is required}"
backup_dir=${POSTGRES_BACKUP_DIR:-/backups}
if [ ! -d "$backup_dir" ]; then
  echo "PostgreSQL backup directory does not exist: $backup_dir" >&2
  exit 1
fi

umask 077
pgpass=/tmp/market-backup.pgpass
cp "$POSTGRES_BACKUP_PGPASS_FILE" "$pgpass"
chmod 600 "$pgpass"

lock_file="$backup_dir/.neko-market-backup.lock"
exec 9>"$lock_file"
if ! flock -n 9; then
  echo "another PostgreSQL backup is already running" >&2
  rm -f "$pgpass"
  exit 1
fi

stamp=$(date -u +%Y%m%d-%H%M%S)
base="$backup_dir/neko-market-${stamp}"
final="${base}.dump"
suffix=0
while [ -e "$final" ] || [ -e "${final}.sha256" ]; do
  suffix=$((suffix + 1))
  final="${base}-${suffix}.dump"
done
partial=$(mktemp "$backup_dir/.neko-market-${stamp}.XXXXXX.partial")
checksum_partial=$(mktemp "$backup_dir/.neko-market-${stamp}.XXXXXX.sha256.partial")
publication_complete=0
cleanup() {
  rm -f "$partial" "$checksum_partial" "$pgpass"
  if [ "$publication_complete" -ne 1 ]; then
    rm -f "$final" "${final}.sha256"
  fi
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

PGPASSFILE="$pgpass" pg_dump \
  --host "$POSTGRES_HOST" \
  --username "$POSTGRES_BACKUP_USER" \
  --dbname "$POSTGRES_DB" \
  --format custom \
  --compress 9 \
  --file "$partial"
pg_restore --list "$partial" >/dev/null
archive_name=$(basename "$final")
checksum_output=$(sha256sum "$partial")
checksum_digest=${checksum_output%% *}
printf '%s  %s\n' "$checksum_digest" "$archive_name" > "$checksum_partial"
mv "$checksum_partial" "${final}.sha256"
# The dump rename is the completion marker. A hard crash can leave an orphaned
# checksum, but never exposes a dump that lacks its verification sidecar.
mv "$partial" "$final"
publication_complete=1
rm -f "$pgpass"
trap - EXIT HUP INT TERM

echo "PostgreSQL backup ready: $final"
