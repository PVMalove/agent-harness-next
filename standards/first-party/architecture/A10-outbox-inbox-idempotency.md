---
id: A10
title: Outbox, Inbox and Idempotency
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A09]
---
# Outbox, Inbox and Idempotency

## Scope

A committed change must reach another process despite crashes.

## Normative Rules

1. Store the event ID and payload with the change.
2. Publish from a relay and mark delivery only after confirmation.

## Boundary Constraints

The consumer must commit its inbox key and local effect together before acknowledgement.

## Example

```sql
WITH target AS (
  SELECT id FROM accounts WHERE id = :account FOR UPDATE
), accepted AS (
  INSERT INTO inbox(consumer, event_id) SELECT 'billing', :id FROM target
  ON CONFLICT (consumer, event_id) DO NOTHING RETURNING 1
)
UPDATE accounts SET balance = balance - :amount
WHERE id = :account AND EXISTS (SELECT 1 FROM accepted);
```

If no row changes, distinguish a duplicate from a missing account before acknowledging the delivery.

## Trade-offs

At-least-once delivery costs inbox space. Retain keys for the full replay window.

## Verification Signals

Stop the relay after broker acceptance and replay the event. Expect one debit.

## Anti-Patterns

Sending the event before the database commits.
