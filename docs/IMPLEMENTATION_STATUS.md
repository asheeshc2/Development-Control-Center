# Implementation Status

## Implemented in this slice
- Standard-library HTTP API with project, task, role, event, run, approval, audit and overview endpoints.
- Local SQLite development persistence for projects, tasks, roles, runs, approvals, events, audit events and sessions; seeded reusable specialist roles.
- Responsive dashboard with project/task creation, role catalogue, task board, approval queue, execution-run view, activity feed and audit trail.
- Single-admin first-run setup and login; no default username or password is created.
- Salted PBKDF2-HMAC-SHA256 password hashing (310,000 iterations).
- First-admin bootstrap uses a one-time operator token stored with mode 0600 and removed after successful setup; account creation is serialized atomically.
- Server-side random sessions in SQLite; HttpOnly, SameSite=Strict cookies with an 8-hour expiry.
- Authentication required for all /api data endpoints; write requests require a CSRF token.
- Exact dashboard-origin allowlist, credentialed CORS, login throttling and security response headers.
- Login, logout and one-time admin setup screens in the dashboard.
- Task-bound approvals require an action and exact target reference; optional run association is validated, duplicate decisions are rejected, and cancelling the decision-note prompt submits nothing.
- Audit records for project/task creation, task status changes and approval decisions.
- Task state transitions are validated; running/review/completed require an acknowledged Hermes task, interrupted pending dispatches can be recovered safely, and existing result text is preserved when an update omits a new result.
- Request JSON must be an object; project/task/approval fields have type and length validation.
- Hermes Kanban board ai-engineering-control-center and project ai-development-control-center registered without switching away from the existing VRAANS IT Helpdesk board.
- Runtime task/event/approval contract v1 and automated API tests covering authentication, project/task creation, mocked Hermes dispatch/status sync, approval decisions and audit persistence.

## Security and deployment notes
- A fresh installation creates data/setup-token with owner-only permissions. Enter that token in the first-run setup screen; it is removed after successful admin creation. Existing admin accounts are unchanged.
- The API currently allows the dashboard origin http://192.168.10.80:8080. Configure CC_WEB_ORIGINS for any future approved hostname.
- The current development servers use HTTP. Keep access on a trusted private LAN/VPN only; do not port-forward or expose ports 8080/8788 to the public internet. For access over untrusted networks, put the dashboard behind HTTPS and set CC_COOKIE_SECURE=1.
- Login throttling is in-memory (five failed attempts per source IP per 15 minutes); a process restart resets this temporary counter.
- SQLite remains local development storage; PostgreSQL production deployment, durable audit export, automated CI and backups/restore tests are not yet implemented.
- Approval decisions are scoped records, but sensitive-action enforcement and single-use consumption are not yet wired into Hermes execution.

## Not yet implemented / not claimed complete
- PostgreSQL production persistence and migrations.
- Automatic Hermes event callbacks, cancellation and child-profile mapping. Manual Hermes Kanban dispatch from the Control Center API and manual status synchronization are implemented.
- n8n signed webhooks and workflow import.
- GitHub OAuth/App integration and Obsidian vault writer.
- Model routing, token/cost accounting, approval enforcement at the Hermes action boundary and audit export.
- Broader automated test suite and CI. Current smoke test: python3 -m unittest discover -s tests -v.

## Local development run
Start API: `python3 apps/control-center-api/server.py`
Serve UI in another terminal: `python3 -m http.server 8080 --directory apps/control-center-web`
Open `http://192.168.10.80:8080`. API listens on port 8788.

## Hermes integration status
- POST /api/tasks/{id}/dispatch creates an idempotent Hermes Kanban task, assigns the configured default profile, and requests an isolated worktree.
- POST /api/integrations/hermes/sync polls the dedicated Hermes board and updates local task/run states. The dashboard exposes Send to Hermes and Sync Hermes controls.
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
