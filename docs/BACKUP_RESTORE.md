## PostgreSQL backup and restore

Create and verify a compressed custom-format PostgreSQL backup:

    scripts/backup_postgres.sh

Backups are written to data/backups, mode 0600, with SHA-256 sidecars. The script retains 14 days. The directory is ignored by Git.

Restore is intentionally guarded and destructive:

    CONFIRM_RESTORE=YES scripts/restore_postgres.sh data/backups/control-center-YYYYMMDDTHHMMSSZ.dump

The restore script checks the SHA-256 sidecar before applying. Run a restore drill against a separate disposable database before relying on this procedure for disaster recovery. A root crontab entry is installed for daily backups at 02:30 Asia/Kolkata. Logs are written to data/postgres-backup.log. Backup files are retained for 14 days. Backups are not encrypted yet, and a restore drill against a disposable database remains outstanding.
