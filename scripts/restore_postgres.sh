#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [[ "${CONFIRM_RESTORE:-}" != "YES" ]]; then
  echo "Refusing restore. Set CONFIRM_RESTORE=YES and pass an exact backup path." >&2
  exit 2
fi
backup="${1:-}"
if [[ -z "$backup" || ! -f "$backup" ]]; then
  echo "Usage: CONFIRM_RESTORE=YES $0 data/backups/file.dump" >&2
  exit 2
fi
sha256sum -c "${backup}.sha256"
docker exec -i cc-postgres sh -lc 'pg_restore --clean --if-exists --no-owner -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$backup"
echo "Restore command completed. Verify the application and row counts before use."
