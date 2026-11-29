# Implementation Status

Updated: 2026-11-29

## Running deployment

- Dashboard: http://192.168.10.80:8080
- API: port 8788
- API and dashboard: systemd services enabled at boot
- Database: PostgreSQL 16 in Docker container cc-postgres
- PostgreSQL host binding: 127.0.0.1:55432
- n8n workflow: AI Development Control Center — Events (active)
- Obsidian folder: /opt/obsidian-vault/AI-Development-Control-Center
- GitHub repository: https://github.com/asheeshc2/Development-Control-Center

## Implemented

- Dashboard for projects, tasks, specialist roles, task board, execution runs, approvals, audit trail, integrations and model usage.
- Single administrator setup/login, PBKDF2 password hashing, one-time setup token for first install, sessions, CSRF, origin allowlist, rate limiting and security headers.
- PostgreSQL 16 runtime storage. Existing SQLite admin, roles and session records were migrated. The original SQLite database is retained as fallback.
- SQLite test adapter and PostgreSQL smoke test; idempotent SQLite-to-PostgreSQL migration utility.
- Hermes Kanban board and project dedicated to this Control Center. Task dispatch uses idempotency keys, isolated worktrees and stale-dispatch recovery.
- Existing Hermes profiles are discovered and stored. Dashboard supports mapping profiles to specialist roles; unmapped roles use the configured default profile.
- Hermes task/run state is polled automatically every 20 seconds, with a manual Sync Hermes action.
- Hermes model usage is read from state.db in read-only mode for Kanban sessions whose worktrees belong to this repository. Import is idempotent and refreshes every 60 seconds. Provider-reported usage can also be posted to the API.
- Task/project Markdown export to the dedicated Obsidian folder. Architecture, roadmap, status, deployment, GitHub, PostgreSQL, backup and review notes are present there.
- PostgreSQL outbox for project/task/dispatch/approval events. Background worker delivers to the active n8n webhook with retry/backoff.
- n8n event workflow is imported, published and active. Webhook smoke tests returned HTTP 200; successful executions were recorded. Workflow currently acknowledges/normalizes events.
- GitHub remote and Actions CI are configured. CI checks SQLite tests, PostgreSQL smoke, Python/JavaScript syntax and whitespace.
- Main branch protection requires pull requests and the test CI status check; conversation resolution is required; force pushes and deletion are disabled.
- Dashboard supports approval-gated GitHub PR creation and squash merge using the authenticated GitHub CLI. Approval is tied to task, action and exact target and is consumed once.
- Approval records support exact task/run/action/target matching and single-use consumption.
- Daily PostgreSQL backup scheduled at 02:30 Asia/Kolkata. Custom-format dumps are verified, SHA-256 sidecars created, 14-day retention applied. Restore script is guarded by explicit confirmation.
- API and dashboard systemd unit files are versioned under deploy/systemd and enabled on the host.

## Remaining release gates

- HTTPS/reverse proxy and secure-cookie mode. Current dashboard/API use HTTP; do not expose or port-forward these services until HTTPS is configured.
- Encrypted off-host backups and a restore drill against a disposable database.
- Versioned database migration framework.
- Hermes event callbacks, cancellation propagation and live event streaming; current status uses background polling.
- GitHub review feedback/status ingestion and automated PR creation from completed Hermes artifacts. The dashboard can create/merge a PR when an approved request is supplied.
- No merge/publish/deploy executor other than the approval-gated GitHub PR actions is wired yet. Deployment targets and environments must be defined before enabling deploy actions.
- n8n downstream email/chat notification nodes require chosen destinations and credentials.
- Usage import captures token/cost metadata available in Hermes state.db. Some sessions are marked included/unknown, so monetary cost may be unavailable.

## Hermes runtime

- Board: ai-engineering-control-center
- Project: ai-development-control-center
- Default profile: default
- Existing discovered profiles: default, general_talk
- Specialist roles are reusable catalogue entries; map existing profiles to roles in the dashboard. No fixed four-child-agent fleet was created.

## Local validation

- API regression tests: env -u CC_DATABASE_URL python3 -m unittest discover -s tests -v
- PostgreSQL smoke: load data/control-center.env, then PYTHONPATH=apps/control-center-api .venv/bin/python scripts/postgres_smoke.py
- Backup: scripts/backup_postgres.sh
- Restore: CONFIRM_RESTORE=YES scripts/restore_postgres.sh path/to/backup.dump (destructive; verify target first)

See docs/ARCHITECTURE.md, docs/ROADMAP.md, docs/DEPLOYMENT.md, docs/GITHUB.md, docs/POSTGRESQL.md, docs/BACKUP_RESTORE.md and docs/REVIEW_FINDINGS.md.
