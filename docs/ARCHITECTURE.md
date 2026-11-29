# Target architecture

## Principles
- One orchestration authority: Hermes.
- Dynamic teams: select role + skill combinations per task; do not create a fixed fleet of 30 named agents.
- Separate orchestration from automation: Hermes plans/delegates; n8n reacts to events and runs deterministic workflows.
- Durable state: PostgreSQL for operational state, GitHub for source, Obsidian for long-lived human-readable knowledge.
- Human control: explicit approval gates for publishing, merging, spending, deleting or touching production systems.
- Secure execution: isolated Docker workers; no host Docker socket exposed to untrusted agents by default.

## Logical flow
1. User creates a project or describes a task.
2. Control Center records request and acceptance criteria.
3. Hermes classifies work, selects reusable roles/skills and delegates bounded subtasks.
4. Agents report lifecycle events and artifact references to the control plane.
5. n8n consumes approved events for notifications, scheduled checks and integrations.
6. GitHub stores code changes and reviewable pull requests.
7. Human approval gates control sensitive external actions.
8. The system writes a project/task report to the configured Obsidian vault.

## Initial domains
Projects/memberships; agent profiles/roles/skills/model assignments; tasks/dependencies/assignments; agent runs/events/artifacts; approvals/policy decisions; model usage/cost estimates; integrations and health.

## Agent model
An agent runtime instance is assembled from a reusable role definition, skill set, model/provider policy, tool permissions and project context. Keep role/skill templates separate from individual run instances. Select models by capability, cost, latency, privacy and availability; do not hard-code one model for every role.

## Integration boundaries
- Hermes: task dispatch, run lifecycle and callbacks through supported interfaces/MCP or a small authenticated bridge after compatibility verification.
- n8n: signed webhooks/API events; workflows are idempotent and do not own canonical task state.
- GitHub: least-privilege repository access; branch/PR operations behind explicit approval and CI gates.
- Obsidian: write Markdown reports only to a user-approved vault path; do not assume vault location or sync method.

## Deployment
Use Docker Compose only after inspecting host ports, volumes, networks, existing DB/Redis, resource limits and services. Start with development services and isolated credentials. Do not expose administrative services publicly by default.

## First-slice non-goals
No autonomous production deployment/merge; no unrestricted shell, host filesystem or Docker socket access; no dozens of concurrent agents; no assumption this ChatGPT session is a persistent background worker; no migration of the archived Design Agent database/application.