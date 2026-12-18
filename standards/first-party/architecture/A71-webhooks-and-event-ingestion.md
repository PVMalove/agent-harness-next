---
id: A71
title: Webhooks and Event Ingestion
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A10]
---
# Webhooks and Event Ingestion

## Scope

A provider delivers signed callbacks or supports polling.

## Normative Rules

1. Rate-limit ingress and authenticate the original body with the provider protocol.
2. Persist an inbox key before returning 2xx.

## Boundary Constraints

Use one active ingestion mode per subscription. Sign outbound attempts and retain their delivery ID across retries.

## Example

```sql
INSERT INTO webhook_inbox (source, delivery_id, body)
VALUES (:verified_source, :delivery, :body)
ON CONFLICT (source, delivery_id) DO NOTHING;
```

## Trade-offs

Early durable acceptance reduces provider retries but requires queue monitoring and pruning.

## Verification Signals

Redeliver a valid callback after a lost response. Expect one job. Reject an altered body.

## Anti-Patterns

Acknowledging a callback before durable admission.
