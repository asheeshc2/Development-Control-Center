# PostgreSQL deployment

The Control Center now supports PostgreSQL through CC_DATABASE_URL. SQLite remains available for isolated tests and local development.

## Current server instance

- PostgreSQL 16 container: cc-postgres
- Database: control_center
- Host binding: 127.0.0.1:55432
- Docker network: cc-internal
- Data volume: cc-postgres-data
- Runtime environment: data/control-center.env (mode 0600; never commit it)
- The API runs from the project virtual environment and reads CC_DATABASE_URL.

## Migration from the previous SQLite database

The migration is additive and idempotent. It inserts only records not already present in PostgreSQL.

Dry-run: .venv/bin/python scripts/migrate_sqlite_to_postgres.py

Apply: .venv/bin/python scripts/migrate_sqlite_to_postgres.py --apply

Load data/control-center.env before running either command. The current administrator hash, roles, and active session were migrated. The original SQLite database remains untouched as a fallback.

## Fresh installation

1. Create a PostgreSQL database and a restricted application user.
2. Set CC_DATABASE_URL in data/control-center.env.
3. Install dependencies with pip install -r requirements.txt.
4. Run the API; server.init() creates the current schema idempotently.
5. Back up the database before schema upgrades.

## Important

- PostgreSQL is the active database for the running API.
- The SQLite source database is retained; it has not been deleted.
- A versioned schema-migration framework and tested backup/restore automation remain release work.
- Do not publish port 55432. It is bound to loopback.

## Backups

Use scripts/backup_postgres.sh to create a verified custom-format dump with a SHA-256 sidecar and 14-day retention. Restore is destructive and requires CONFIRM_RESTORE=YES; see docs/BACKUP_RESTORE.md. Scheduling and a restore drill remain outstanding.
