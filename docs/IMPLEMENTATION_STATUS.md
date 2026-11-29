# Implementation Status

## Implemented

- Control Center API and responsive dashboard for projects, tasks, roles, events, runs, approvals, audit and overview.
- PostgreSQL 16 is the active runtime database. Existing SQLite administrator, roles and session data were migrated; the original SQLite database remains as a fallback.
- SQLite remains supported for isolated tests and local development. PostgreSQL adapter and idempotent SQLite-to-PostgreSQL migration script are included.
- Single-admin setup/login, salted PBKDF2-HMAC-SHA256 hashing, one-time setup token, sessions, CSRF, origin allowlist, rate limiting and security headers.
- Dedicated Hermes Kanban board and project. Control Center dispatches work into isolated Hermes worktrees, uses idempotency keys, recovers stale pending dispatches and synchronizes task/run state automatically every 20 seconds, with a manual sync control.
- Hermes profile discovery and role-to-profile mapping. Existing profiles default and general_talk were discovered and registered; no new child agents were created.
- Approval requests are scoped to task, run, action and exact target. Approval consumption is atomic and single-use through the consume endpoint. Actual merge/deploy/publish executors are not connected yet.
- PostgreSQL outbox for project/task/dispatch/approval events. A background worker delivers events to the active n8n webhook with retries and backoff.
- Dedicated n8n workflow imported, published and activated: AI Development Control Center — Events. Production webhook smoke test returned HTTP 200; two successful executions were recorded.
- Obsidian writer exports project/task notes to a dedicated vault folder. Architecture, roadmap, implementation status, PostgreSQL and review notes have been copied into that folder. Existing IT Service Helpdesk notes were not modified.
- GitHub remote origin is configured to https://github.com/asheeshc2/Development-Control-Center.git; current code is pushed to main.
- GitHub Actions CI workflow runs SQLite regression tests, PostgreSQL smoke tests, Python/JavaScript syntax checks and whitespace validation.
- Model usage dashboard imports per-model token/cost metadata read-only from Hermes state.db for this repository's Kanban worktrees and accepts additional provider-reported usage records. The import is idempotent and refreshes every 60 seconds.
- Automated API tests cover authentication, project/task creation, Hermes dispatch/sync, profile sync/mapping, Obsidian export, usage reporting, approvals and single-use approval consumption.

## Deployment and remaining release gates

- Current API uses PostgreSQL and is running on port 8788; dashboard is served on port 8080. Both API and dashboard are enabled as systemd services and start automatically after reboot.
- PostgreSQL container uses a dedicated data volume and loopback-only host port 55432.
- n8n workflow is active; outbox delivery is at-least-once. Downstream notification nodes (email/chat) need destination accounts and credentials.
- Obsidian export path is /opt/obsidian-vault/AI-Development-Control-Center.
- HTTP is still used between dashboard and API. Do not port-forward the services. HTTPS/reverse-proxy deployment and secure-cookie mode remain to be completed before untrusted-network access.
- Versioned database migrations, encrypted backups and a restore drill remain to be implemented. Daily 02:30 Asia/Kolkata PostgreSQL backups are scheduled; the script verifies custom-format dumps with SHA-256 checksums and 14-day retention.
- Hermes automatic callbacks, cancellation propagation and live event streaming remain outstanding; status synchronization uses automatic 20-second polling plus a manual dashboard action.
- GitHub remote and CI are configured. Dashboard PR creation and squash-merge endpoints use the authenticated gh CLI and require an approved task/action/exact-target record, consumed once. Main requires a PR and the test CI check; force pushes/deletions are disabled. Automated review feedback ingestion is not yet connected.
- Hermes model usage is imported automatically for Kanban sessions in this repository's worktrees; provider-specific cost values may be unavailable or marked included.
- Approval consumption is available, but no merge/publish/deploy executor is currently wired to require it.
- n8n currently acknowledges events; choose notification destinations and credentials before adding email/chat delivery nodes.

## Hermes integration status
- POST /api/tasks/{id}/dispatch creates an idempotent Hermes Kanban task, selects a mapped existing profile when configured, and requests an isolated worktree.
- POST /api/integrations/hermes/sync polls the dedicated Hermes board; a background worker also polls every 20 seconds and updates local task/run states.
- POST /api/agents/profiles/sync refreshes the existing Hermes profile catalogue; PATCH /api/agents/profiles/{id} maps a profile to a specialist role.
- Automatic polling is enabled; Hermes event callbacks, cancellation propagation and live event streaming are not yet enabled.

## Local development run
Start API: `python3 apps/control-center-api/server.py`
Serve UI in another terminal: `python3 -m http.server 8080 --directory apps/control-center-web`
Open `http://192.168.10.80:8080`. API listens on port 8788.

## Hermes integration status
- POST /api/tasks/{id}/dispatch creates an idempotent Hermes Kanban task, assigns the configured default profile, and requests an isolated worktree.
- POST /api/integrations/hermes/sync polls the dedicated Hermes board; a background worker also polls every 20 seconds and updates local task/run states. The dashboard exposes Send to Hermes and Sync Hermes controls.
- Dispatch uses a fixed argument list (no shell), bounded timeout and per-task idempotency key. A stale pending dispatch is recovered after 120 seconds and retried with the same idempotency key.
- Sync is manual; webhook callbacks and automatic polling are not yet enabled.

## Current Hermes discovery
- Hermes Agent is installed and its gateway reports running.
- Configured profiles discovered: default and general_talk.
- Hermes Kanban already supports boards, task assignment, isolated workspaces and dispatcher execution.
- Existing board vraans_it_service_helpdesk was left as the active board and was not modified.
- New board ai-engineering-control-center and project ai-development-control-center were registered for this repository.
- No child profiles were created, deleted, renamed or reassigned during discovery. Control Center dispatch currently routes to the existing default profile; specialist role-to-profile mapping is still pending.

See docs/REVIEW_FINDINGS.md for the read-only Hermes review and the disposition of its findings.
