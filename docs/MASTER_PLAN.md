# AI Development Control Center — Master Plan

Date: 2026-11-29
Status: Active implementation; initial dashboard/API slice and approval/audit foundation implemented.

## 1. Product vision

Build one self-hosted AI Development Control Center that can manage multiple software projects and dynamically assemble a suitable AI workforce for each project or task. The workforce must be reusable across projects. Do not hard-code a permanent team of four agents or create dozens of always-running agents.

## 2. The three intelligence/execution layers

### ChatGPT — strategic brain and independent reviewer
- Discuss goals with the user and convert intent into product requirements.
- Help shape architecture, break work into milestones and define acceptance criteria.
- Review plans, code, security findings and delivery reports.
- Provide human-facing reasoning and decisions.
- Important boundary: this ChatGPT conversation is not a persistent background daemon. Any automated handoff must use an explicitly configured API, connector or approved workflow.

### Hermes — primary runtime orchestrator
- Receive approved tasks from the Control Center.
- Understand task type and complexity.
- Select suitable role/skill profiles and models.
- Create and coordinate bounded agent runs, manage dependencies and collect results.
- Report lifecycle events, blockers and artifacts to the Control Center.
- Remain the single authority for agent execution and delegation.

### n8n — workflow automation and integration engine
- Receive signed events/webhooks from the Control Center or Hermes.
- Run deterministic workflows: notifications, scheduled checks, approvals, report delivery and integrations.
- Retry/idempotency/error handling for workflows.
- Do not make n8n a second competing agent orchestrator or the canonical task database.

## 3. Reusable agent workforce

Use role templates and skills, not a fixed set of permanent child agents.

Role catalogue (initial):
1. Product Manager / Business Analyst
2. Research Analyst
3. Solution Architect
4. UI/UX Designer
5. Frontend Developer
6. Backend Developer
7. Database/API Engineer
8. QA & Automation Engineer
9. Security Reviewer
10. Performance Engineer
11. DevOps / Release Engineer
12. Technical Writer

A task planner chooses only the roles needed. Example: a small API bug may need Backend Developer + QA; a new SaaS product may need Product, Architect, UX, Frontend, Backend, QA, Security and DevOps.

Each runtime agent instance is composed from:
- role definition
- reusable skill set
- selected model/provider policy
- scoped project context
- allowed tools and permissions
- task instructions and acceptance criteria

The existing four Hermes child agents are not automatically deleted, replaced or duplicated. They can later be mapped to roles or reused if their capabilities fit, after the user-approved integration checks.

## 4. Control Center dashboard

Primary screens:
- Overview: active projects, active tasks, agent runs, blocked work and recent activity.
- Projects: goals, requirements, milestones, repository links and project knowledge.
- Workforce: role/skill catalogue, available agent profiles, model assignment and health.
- Task board: backlog, dependencies, priority, assignee, status and acceptance criteria.
- Live activity: agent run timeline, handoffs, retries, errors and artifacts.
- Approvals: merge, publish, deploy, spend, delete and production-impact approvals.
- Models & usage: model per run, token usage, latency and cost (provider-reported values separated from estimates).
- Reports: code review, test results, security findings and project summaries.
- Settings: integrations, credentials references, access policies and audit logs.

## 5. Core architecture and source of truth

- Control Center Web: dashboard and human approval interface.
- Control Center API: projects, tasks, role/skill registry, runs, events, approvals and reporting APIs.
- PostgreSQL: authoritative operational state.
- Hermes adapter: dispatch tasks and ingest run events/results.
- n8n adapter: signed, idempotent workflow events.
- GitHub: source code, branches, commits, pull requests and CI results.
- Obsidian: human-readable long-term project knowledge and generated reports.
- Docker: reproducible services and isolated execution workers.

Do not assume the Obsidian vault path, GitHub permissions, Hermes API shape or n8n credential state. Discover/confirm these before enabling each integration.

## 6. Security and operating rules

- Least-privilege access per project and tool.
- No secrets in prompts, logs, reports or UI.
- No unrestricted host shell or Docker socket for agents.
- Execute generated/customer code only in isolated, disposable containers with resource and network limits.
- Require human approval before merging, publishing, deploying, spending money, deleting data or changing production.
- Record every task, run, state transition, approval and artifact reference.
- Add timeouts, retry limits, cancellation, concurrency limits and failure queues.
- Keep user data and project contexts isolated.

## 7. Delivery roadmap

### Phase 0 — Product and integration contract
- Confirm this plan and the dashboard scope.
- Define project/task/agent/run/event/approval data contracts.
- Confirm safe integration boundaries for Hermes, n8n, GitHub and Obsidian.
- Do not change existing Hermes agents or production workflows during discovery.

### Phase 1 — Foundation
- Build Control Center API and PostgreSQL schema.
- Build dashboard shell: Overview, Projects, Tasks, Workforce and Activity.
- Add authentication, RBAC and audit events.
- Add local Docker Compose development environment only after checking port and volume conflicts.

### Phase 2 — Hermes vertical slice
- Connect Hermes as the single runtime orchestrator.
- Register role/skill profiles.
- Create one test project and one harmless task.
- Hermes selects one or two role profiles, executes, and posts lifecycle events.
- Display live status, result and artifact links in the dashboard.

### Phase 3 — n8n automation
- Add signed event webhooks.
- Add notification and scheduled-report workflows.
- Add approval workflow for one sensitive operation.
- Verify retries and idempotency; keep task state in PostgreSQL.

### Phase 4 — Project delivery integrations
- GitHub branch/PR/CI status and review links.
- Obsidian project report generation to a confirmed vault path.
- Add project templates and repeatable onboarding.

### Phase 5 — Workforce intelligence and scale
- Dynamic role selection and dependency planning.
- Capability-based model routing by quality, cost, latency and privacy.
- Per-agent/run usage and performance analytics.
- Concurrency controls and support for larger teams (20–50 concurrent role instances only when resources and task queues permit).

## 8. First acceptance milestone

The first milestone is complete only when:
1. A user can create a project and task in the dashboard.
2. The task is persisted in PostgreSQL.
3. Hermes receives the task and selects an appropriate role/skill profile.
4. A bounded agent run starts and emits status events.
5. The dashboard shows queued/running/completed or failed status.
6. The result and logs/artifact references are attached to the task.
7. A human approval gate blocks a sensitive action until approved.
8. A project report can be written to the approved Obsidian location.
9. Tests demonstrate failure, retry and cancellation behavior.

## 9. Explicit non-goals for the first release

- No fixed four-agent workforce.
- No forced adoption of OpenHands, CrewAI, AutoGPT or another framework before a demonstrated need.
- No autonomous production deployment or automatic merge.
- No replacement of Hermes as the primary orchestrator.
- No assumption that ChatGPT runs continuously in the background.
- No deletion of the archived Design Agent backup.

## 10. Current implementation status

Implemented:
- Authenticated Control Center dashboard and standard-library API.
- SQLite development schema for projects, tasks, roles, sessions, runs, approvals, events and audit events.
- Dashboard project/task creation, role catalogue, approval requests/decisions, execution-run view, activity feed and audit view.
- Automated API flow test for authentication, project/task creation, approval decision and audit persistence.
- Hermes Kanban board ai-engineering-control-center and Hermes project ai-development-control-center registered against /home/itman/agent-army; the existing VRAANS IT Helpdesk board remains the active board.
- Control Center can dispatch tasks to Hermes Kanban in isolated Git worktrees and manually synchronize Hermes task states.
- Runtime contract v1 documenting task dispatch, lifecycle events and approval boundaries.

Not yet implemented:
- Automatic Hermes event callbacks and continuous lifecycle synchronization; current synchronization is user-triggered from the dashboard.
- PostgreSQL migration, n8n workflows, GitHub integration and Obsidian writer.
- Production deployment hardening, HTTPS reverse proxy, persistent rate limiting, automated CI and full RBAC.

The previous Design Agent project remains archived separately. Do not describe pending integrations as complete.
