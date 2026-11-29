# Implementation Status

## Implemented in this slice
- Standard-library HTTP API with project, task, role, event, run, approval, audit and overview endpoints.
- Local SQLite development persistence for projects, tasks, roles, runs, approvals, events, audit events and sessions; seeded reusable specialist roles.
- Responsive dashboard with project/task creation, role catalogue, task board, approval queue, execution-run view, activity feed and audit trail.
- Single-admin first-run setup and login; no default username or password is created.
- Salted PBKDF2-HMAC-SHA256 password hashing (310,000 iterations).
- Server-side random sessions in SQLite; HttpOnly, SameSite=Strict cookies with an 8-hour expiry.
- Authentication required for all /api data endpoints; write requests require a CSRF token.
- Exact dashboard-origin allowlist, credentialed CORS, login throttling and security response headers.
- Login, logout and one-time admin setup screens in the dashboard.
- Approval request and approve/reject endpoints; duplicate decisions are rejected.
- Audit records for project/task creation, task status changes and approval decisions.
- Hermes Kanban board ai-engineering-control-center and project ai-development-control-center registered without switching away from the existing VRAANS IT Helpdesk board.
- Runtime task/event/approval contract v1 and an automated end-to-end API test.

## Security and deployment notes
- First visit to http://192.168.10.80:8080 opens one-time admin setup. Choose a unique password of at least 12 characters; it is never stored in plaintext.
- The API currently allows the dashboard origin http://192.168.10.80:8080. Configure CC_WEB_ORIGINS for any future approved hostname.
- The current development servers use HTTP. Keep access on a trusted private LAN/VPN only; do not port-forward or expose ports 8080/8788 to the public internet. For access over untrusted networks, put the dashboard behind HTTPS and set CC_COOKIE_SECURE=1.
- Login throttling is in-memory (five failed attempts per source IP per 15 minutes); a process restart resets this temporary counter.
- SQLite remains local development storage; PostgreSQL production deployment, durable audit logging and automated CI are not yet implemented.

## Not yet implemented / not claimed complete
- PostgreSQL production persistence and migrations.
- Live Hermes task dispatch, child-agent runtime mapping, event callback and cancellation. Hermes is installed and its Kanban engine is available; the Control Center adapter is not connected yet.
- n8n signed webhooks and workflow import.
- GitHub OAuth/App integration and Obsidian vault writer.
- Model routing, token/cost accounting, approval service and audit export.
- Broader automated test suite and CI. Current smoke test: python3 -m unittest discover -s tests -v.

## Local development run
Start API: `python3 apps/control-center-api/server.py`
Serve UI in another terminal: `python3 -m http.server 8080 --directory apps/control-center-web`
Open `http://192.168.10.80:8080`. API listens on port 8788.

## Current Hermes discovery
- Hermes Agent is installed and its gateway reports running.
- Configured profiles discovered: default and general_talk.
- Hermes Kanban already supports boards, task assignment, isolated workspaces and dispatcher execution.
- Existing board vraans_it_service_helpdesk was left as the active board and was not modified.
- New board ai-engineering-control-center and project ai-development-control-center were registered for this repository.
- No child profiles were created, deleted, renamed or reassigned during discovery.
