# Hermes Read-only Review — 2026-11-29

## Review scope
Hermes task t_93e752ad reviewed baseline commit 709b370 in an isolated Git worktree. The worker inspected source and tests only; it did not edit files or contact live services.

## Findings and disposition

| Finding | Disposition |
|---|---|
| First-admin setup was not atomic and had no operator proof | Atomic singleton creation added with BEGIN IMMEDIATE and a one-time setup token in data/setup-token (0600), removed after setup. |
| Cancelling the approval-note prompt still submitted a decision | Fixed: cancel now exits without submitting. |
| Approvals were not bound to a target/run | Approval now requires a task, action and exact target reference; optional run_id must belong to that task. Enforcement by sensitive-action executors and single-use consumption remain pending. |
| Task status transitions were arbitrary and result text could be erased | Added an explicit transition graph, require a Hermes acknowledgement before running/review/completed, and preserve existing result when omitted. |
| Request body and field types were weakly validated | JSON object-only parsing and validation for project, task and approval inputs added. |
| Write responses could arrive before SQLite committed | Added explicit commits before sending success responses; repeated flow tests pass. |
| Test bypassed HTTP session cookie issuance | Test now uses the real setup response cookie and CSRF token. |

## Follow-up verification
A second Hermes review of commit d54712f confirmed the bootstrap, setup preflight, approval-dialog cancellation, result preservation and commit-before-response fixes. It identified stale pending dispatch recovery and an acknowledgement guard as remaining issues at that commit.
- Added stale pending-run recovery after 120 seconds; retry uses the same Hermes idempotency key.
- Added a guard requiring a persisted Hermes acknowledgement before manual transitions to running, review or completed (commit 3eccf77).
- Approval consumption at the sensitive-action boundary remains unimplemented.

## Remaining release gates
1. Enforce approval checks inside the actual merge/publish/deploy/spend/delete execution boundary; never rely on the UI alone.
2. Add signed/idempotent Hermes callbacks and explicit run acknowledgement/cancellation.
3. Add durable PostgreSQL persistence, backup/restore tests and CI.
4. Add a fresh-install setup test and an operator runbook.
5. Add a harmless live round-trip test from dashboard dispatch through Hermes completion and dashboard synchronization.

## Review conclusion
The current code is a working development prototype with a tested Hermes Kanban dispatch adapter and manual status synchronization. It is not yet a production release. The review was against the baseline commit; subsequent fixes above were implemented separately and tested locally.
