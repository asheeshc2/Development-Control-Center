# Control Center API

Run with python3 apps/control-center-api/server.py. Listens on port 8788. SQLite is the current development store; PostgreSQL migration is still pending.

## Endpoints

- GET /health
- GET /api/auth/session
- POST /api/auth/setup, /api/auth/login, /api/auth/logout
- GET /api/overview, /api/projects, /api/tasks, /api/roles, /api/events, /api/runs, /api/approvals, /api/audit
- GET /api/integrations/hermes/status
- POST /api/projects, /api/tasks
- POST /api/tasks/{id}/dispatch — creates an idempotent Hermes Kanban task on the configured board/profile, using an isolated Git worktree. A stale pending dispatch is recovered after 120 seconds and retried idempotently.
- POST /api/integrations/hermes/sync — manually polls Hermes Kanban and synchronizes local task/run status.
- POST /api/approvals
- PATCH /api/tasks/{id}, PATCH /api/approvals/{id}

All data endpoints require an authenticated session. All write endpoints require the CSRF token. Manual transitions to running, review or completed require a persisted Hermes task acknowledgement. The Hermes adapter invokes a fixed CLI argument list without a shell; it does not accept arbitrary commands from clients.

## Hermes configuration

Environment variables:
- CC_HERMES_BIN (default: discovered hermes executable)
- CC_HERMES_BOARD (default: ai-engineering-control-center)
- CC_HERMES_PROJECT (default: ai-development-control-center)
- CC_HERMES_PROFILE (default: default)

Current lifecycle synchronization is manual. Automatic webhook callbacks, cancellation, profile/role mapping, and approval enforcement inside Hermes are pending.
