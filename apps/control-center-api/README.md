# Control Center API (MVP)

Run with `python3 apps/control-center-api/server.py`. Listens on port 8788. Uses SQLite local-development storage only. This is intentionally not presented as the production PostgreSQL deployment.

Endpoints: `GET /health`, `/api/overview`, `/api/projects`, `/api/tasks`, `/api/roles`, `/api/events`; `POST /api/projects`, `POST /api/tasks`, `PATCH /api/tasks/{id}`.
