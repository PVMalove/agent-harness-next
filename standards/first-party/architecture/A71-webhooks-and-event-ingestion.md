---
id: A71
title: Webhooks and Event Ingestion
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A10
---
# Webhooks and Event Ingestion

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A10 · Outbox, Inbox and Idempotency](A10-outbox-inbox-idempotency.md)

A provider delivers signed callbacks or supports polling.

## Normative Rules

1. Authenticate ingress using the provider's documented signature or
   shared-secret header.
2. Apply a dedicated quota and reject oversized or malformed payloads
   before expensive processing.

## Boundary Constraints

Persist the provider ID and delivery key in an inbox before returning
2xx.
Defer processing to consumers.
If switching from polling, stop the previous cursor owner and
deduplicate overlap before enabling more replicas.

## Example

```sql
INSERT INTO webhook_inbox (source, delivery_id, body)
VALUES (:verified_source, :delivery, :body)
ON CONFLICT (source, delivery_id) DO NOTHING;
```

### Webhook replay after timeout

#### Arrange

Verify a signed delivery and persist its provider event key.
Drop the successful HTTP response before it reaches the sender.

#### Exercise the boundary

Replay the original body and submit a modified body with the old
signature.
Inspect admission and worker attempts independently.

#### Inspect the outcome

The authentic duplicate reuses the recorded outcome.
The invalid delivery creates no work and the original accepted event
still completes.

### A10 · Outbox, Inbox and Idempotency

A relay claims committed records with a lease.
On a partial interruption it completes only the processed prefix.
For a consumer, a unique key over consumer and event ID guards the same
transaction as the business effect.

Test a producer crash before commit, a relay crash after broker
acceptance and a consumer crash before ACK.
Count committed effects separately from delivery attempts.

### Design review

Rate-limit ingress and authenticate the original body with the provider
protocol.
Persist an inbox key before returning 2xx.

Use one active ingestion mode per subscription.
Sign outbound attempts and retain their delivery ID across retries.

Redeliver a valid callback after a lost response.
Expect one job.
Reject an altered body.

## Trade-offs

Early durable acceptance reduces provider retries but requires queue
monitoring and pruning.

## Verification Signals

Replay the final polled update by webhook, interrupt a worker after
admission and retain keys through the provider retry window.
Confirm one effect and no loss on restart.

[Catalog evidence, A71](https://github.com/PVMalove/agent-harness-next/issues/834)
Reject an invalid provider secret before storing a webhook update.

## Anti-Patterns

Acknowledging a callback before durable admission.
