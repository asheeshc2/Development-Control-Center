#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [[ ! -f data/postgres.env ]]; then
  echo "Missing data/postgres.env" >&2
  exit 1
fi
mkdir -p data/backups
chmod 700 data/backups
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
dest="data/backups/control-center-${stamp}.dump"
docker exec cc-postgres sh -lc 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$dest"
test -s "$dest"
docker cp "$dest" cc-postgres:/tmp/control-center-backup-verify.dump >/dev/null
docker exec cc-postgres pg_restore --list /tmp/control-center-backup-verify.dump >/dev/null
docker exec cc-postgres rm -f /tmp/control-center-backup-verify.dump
chmod 600 "$dest"
sha256sum "$dest" > "${dest}.sha256"
chmod 600 "${dest}.sha256"
find data/backups -type f -name 'control-center-*.dump*' -mtime +14 -delete
echo "Backup created and verified: $dest"
