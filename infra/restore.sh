#!/bin/sh
# Restore an X-Blog backup produced by infra/backup.sh.
# Usage: infra/restore.sh <YYYY-MM-DD> [backup-dir]
set -eu
stamp="${1:?usage: restore.sh <YYYY-MM-DD> [backup-dir]}"
backup_dir="${2:-/var/backups/xblog}"
cd /opt/x-blog

checksum_file="SHA256SUMS-$stamp"
if [ ! -f "$backup_dir/$checksum_file" ]; then
  echo "restore.sh: missing $backup_dir/$checksum_file" >&2
  exit 1
fi
(cd "$backup_dir" && sha256sum -c "$checksum_file")
docker compose stop frontend backend worker

restarted=0
restore_stack() {
  if [ "$restarted" -eq 0 ]; then
    restarted=1
    docker compose start backend worker frontend
  fi
}
trap restore_stack EXIT

docker compose exec -T postgres pg_restore -U xblog -d xblog \
  --clean --if-exists --single-transaction < "$backup_dir/db-$stamp.dump"
# Use a one-off container so extraction works after backend was stopped.
docker compose run --rm --no-deps -T backend \
  tar -C /app/static -xzf - uploads avatars < "$backup_dir/static-$stamp.tar.gz"

restore_stack
curl -fsS http://127.0.0.1:18888/health >/dev/null
