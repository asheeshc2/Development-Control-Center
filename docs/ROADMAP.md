# Roadmap

## Phase 0 — Preserve and discover
- [x] Move previous Design Agent repository to protected backup.
- [x] Verify archived files using SHA-256 checksums.
- [x] Create clean Control Center scaffold.
- [ ] Audit Hermes runtime, four child agents, models, tools, concurrency and session/event interfaces without exposing secrets.
- [ ] Audit n8n workflows, version, webhooks and connection health without reading credential values.
- [ ] Inventory Docker host ports, networks, volumes, resource limits and services.
- [ ] Confirm approved Obsidian vault path and integration method.

## Phase 1 — Contracts and architecture proof
- [ ] Define versioned project/task/agent/run/event/approval contracts.
- [ ] Define Hermes dispatch/callback adapter and validate with one harmless test task.
- [ ] Define n8n event contract and one idempotent notification workflow.
- [ ] Define authentication, authorization, audit and secret-handling model.

## Phase 2 — First vertical slice
- [ ] API creates project and task.
- [ ] Hermes accepts and delegates one bounded task.
- [ ] Run events update task/agent status.
- [ ] Dashboard shows project, task, agent, run timeline and failure state.
- [ ] Human approval is required for one sensitive action.
- [ ] GitHub artifact/PR link is recorded (no automatic merge).
- [ ] Obsidian report is written to the approved vault location.

## Phase 3 — Reusable workforce
- [ ] Agent/role registry and reusable skill catalogue.
- [ ] Capability-based model routing and per-role policy.
- [ ] Dynamic team composition and dependency scheduling.
- [ ] Per-agent usage/cost telemetry; distinguish provider-reported values from estimates.

## Phase 4 — Scale and harden
- [ ] Queue limits, retries, cancellation, timeouts and dead-letter handling.
- [ ] Tenant/project isolation, RBAC and secret vault integration.
- [ ] Isolated Docker execution workers and resource/network policies.
- [ ] Observability, backup/restore and operational runbooks.

No phase is complete without tests and recorded acceptance evidence.