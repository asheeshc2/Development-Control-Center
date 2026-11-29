# Control Center — Quick Start

## Open and sign in
Open http://192.168.10.80:8080 and sign in with the existing admin account.

A fresh installation shows first-run setup. The one-time operator token is stored in data/setup-token on the server with owner-only permissions. Read it on the server and enter it in the setup form. The token is removed after the first admin account is created.

## Create and dispatch work
1. Create a project.
2. Create a task and include its goal, constraints and acceptance criteria in the description.
3. Choose a requested specialist role if useful. The role is sent as task context; role-to-Hermes-profile mapping is not enabled yet.
4. Select Send to Hermes to create a task on the dedicated Hermes Kanban board. It is assigned to the existing default profile and uses a separate Git worktree.
5. Select Sync Hermes to import the latest task status into the Control Center.

The dispatch call is idempotent per Control Center task. It does not run arbitrary shell commands. Hermes may start the task through its configured dispatcher; execution state is not considered running until Hermes reports it.

## Approvals
Create an approval against a specific task, choose the action, specify the exact target (such as a branch, environment or resource), and describe why approval is needed. Approve or reject it in the queue. Cancelling the decision-note prompt cancels the decision.

Important: approval records are scoped and audited, but sensitive-action enforcement and single-use consumption are not yet integrated into Hermes. Do not treat an approved record as permission to perform a production action until that enforcement is implemented.

## Current limitations
- Hermes status synchronization is manual; automatic callbacks/polling are not enabled.
- All dispatched work currently uses the existing default Hermes profile.
- PostgreSQL, n8n, GitHub, Obsidian, model usage analytics and CI remain future integration work.
- The current servers use HTTP. Do not publish/port-forward the dashboard or API.

## Integrations

- Use Export to Obsidian on a project or task to write a Markdown note into the configured vault folder.
- Sync Hermes profiles, then map existing profiles to specialist roles. Unmapped roles use the configured default profile.
- The n8n webhook receives project/task/approval events from a PostgreSQL outbox. Delivery retries automatically; the dashboard can also flush pending events.
- Model usage is imported from Hermes state.db for Kanban sessions whose worktrees belong to this repository. Additional providers can POST actual token/cost records to /api/usage. The dashboard does not invent costs when the provider marks them included or unknown.
- Hermes task status is polled in the background every 20 seconds; manual Sync Hermes remains available.
- PostgreSQL backups: scripts/backup_postgres.sh. Restore is destructive and requires CONFIRM_RESTORE=YES.
