#!/bin/sh
# Crash-safe backup of the composed X-Blog stack.
# Install on the server as /usr/local/bin/xblog-backup.sh (mode 700).
set -eu
umask 077
cd /opt/x-blog

exec 9>/run/lock/xblog-backup.lock
flock -n 9

dest=/var/backups/xblog
install -d -m 700 "$dest"
tmp="$(mktemp -d "$dest/.tmp.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
stamp="$(date -u +%Y-%m-%d)"

docker compose exec -T postgres pg_dump -U xblog -d xblog -Fc > "$tmp/db-$stamp.dump"
# Validate with the postgres container's pg_restore so hosts without
# postgresql-client (e.g. Oracle Ubuntu images) still work.
docker compose exec -T postgres pg_restore --list < "$tmp/db-$stamp.dump" >/dev/null
docker compose exec -T backend tar -C /app/static -czf - uploads avatars \
  > "$tmp/static-$stamp.tar.gz"
gzip -t "$tmp/static-$stamp.tar.gz"
# Per-stamp checksum file: restoring an older stamp must not be checked
# against the newest backup's checksums.
(cd "$tmp" && sha256sum "db-$stamp.dump" "static-$stamp.tar.gz" > "SHA256SUMS-$stamp")

mv "$tmp/db-$stamp.dump" "$tmp/static-$stamp.tar.gz" "$tmp/SHA256SUMS-$stamp" "$dest/"
find "$dest" -maxdepth 1 -type f \
  \( -name 'db-*.dump' -o -name 'static-*.tar.gz' -o -name 'SHA256SUMS-*' \) -mtime +14 -delete
