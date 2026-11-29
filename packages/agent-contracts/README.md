# Agent Runtime Contract v1

## Authority
Hermes is the only runtime orchestrator. The Control Center stores tasks, run records, approvals and audit events; it does not spawn child agents itself.

## Task dispatch envelope
```json
{
  "contract_version": "1.0",
  "task_id": "uuid",
  "project_id": "uuid",
  "title": "string",
  "description": "string",
  "acceptance_criteria": ["string"],
  "priority": "low|normal|high|urgent",
  "requested_role_id": "role-id|null",
  "context_refs": [],
  "permission_profile": "development-only",
  "approval_required_for": ["merge", "publish", "deploy", "spend", "delete", "production_change"]
}
```

## Run lifecycle
Allowed run states: pending, queued, running, waiting_approval, completed, failed, cancelled.
Hermes reports events with contract_version, event_id (idempotency key), task_id, run_id, event_type, timestamp, and a payload object.
The adapter must authenticate callbacks with a rotating shared secret or signed requests, reject replayed event IDs, enforce payload size limits, and never accept arbitrary shell commands from callbacks.

## Approval boundary
Approval records are decisions, not execution permissions by themselves. Hermes must check an approved action and matching task/run before performing a sensitive operation. Approval is single-use and scoped to the requested action and target.

## Current implementation boundary
The current API has local SQLite records for tasks, runs, approvals and audit. Hermes dispatch/callback is not yet connected. Do not mark a task as running or create a run until an actual Hermes execution is acknowledged.
