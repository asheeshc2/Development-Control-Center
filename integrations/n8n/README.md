# n8n integration

Workflow: AI Development Control Center — Events
Workflow ID: cc-control-center-events-2026
Webhook: POST /webhook/ai-development-control-center/events

The workflow is imported and published in the existing n8n instance. It validates/normalizes the incoming event envelope and responds with an acknowledgement. It is intentionally separate from existing workflows.

The API writes project/task/dispatch/approval events into the PostgreSQL outbox. A background worker sends pending events to CC_N8N_WEBHOOK_URL with retries and backoff. Delivery is at-least-once; consumers should deduplicate by event_id.

The workflow currently acknowledges events. Add email/chat/approval routing as separate nodes after choosing the required destination and credentials. No notification credential has been assumed or created.
