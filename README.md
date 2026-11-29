# AI Development Control Center

A self-hosted, reusable AI software-development workforce and operations control plane.

## Product goal
A single place to coordinate multiple software projects and dynamically assemble specialist agents for each task. Roles and skills are reusable; teams are composed per project/task rather than hard-coded as one permanent team.

## Core responsibilities
- **Hermes:** primary execution orchestrator and agent delegation authority.
- **ChatGPT:** product reasoning, architecture, task decomposition and independent review, through explicitly configured handoffs where automation is required.
- **n8n:** event-driven integrations, notifications, approvals and scheduled workflows.
- **Control Center:** project, agent, task, run, event, approval and usage dashboard/API.
- **PostgreSQL:** operational source of truth.
- **Obsidian:** durable human-readable project knowledge and reports.
- **GitHub:** code, branches, commits and pull-request source of truth.
- **Docker:** reproducible services and isolated execution environments.

## Repository status
Fresh scaffold created 2026-11-29. Previous Design Agent project moved intact to `/home/itman/backups/agent-army-backup-20261129-1155`; its 28,108-file SHA-256 manifest verified with zero failures.

## First milestone
One end-to-end vertical slice: create a project/task, Hermes delegates it, agent lifecycle events update the dashboard, one human approval is recorded, GitHub result is linked, and a project report is written to the approved Obsidian vault.

## Structure
- `apps/control-center-api/` — control-plane API
- `apps/control-center-web/` — web dashboard
- `packages/agent-contracts/` — shared agent/task/event contracts
- `workflows/n8n/` — n8n workflow definitions
- `knowledge/obsidian/` — vault integration notes/templates
- `infra/` — Docker/deployment configuration
- `docs/` — architecture, security, decisions and roadmap

See `docs/ARCHITECTURE.md` and `docs/ROADMAP.md` before implementation.
## Tests
Run API flow tests with python3 -m unittest discover -s tests -v.

## Hermes workspace
A dedicated Hermes Kanban board (ai-engineering-control-center) and project (ai-development-control-center) are registered for this repository. The existing VRAANS IT Helpdesk board remains untouched and active. The Control Center can dispatch tasks to Hermes Kanban in isolated worktrees and manually synchronize status. Automatic callbacks and role-to-profile mapping remain pending.
