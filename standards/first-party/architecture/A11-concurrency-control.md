---
id: A11
title: Concurrency Control
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A21]
---
# Concurrency Control

## Scope

Two writers can change the same row.

## Normative Rules

1. Compare the expected version in the update predicate.
2. Increment it atomically and treat zero affected rows as a conflict or missing record.

## Boundary Constraints

Use transaction advisory locks only when every writer follows the protocol. Reserve SKIP LOCKED for independent queue items.

## Example

```sql
UPDATE orders SET state = 'paid', version = version + 1
WHERE id = :id AND state = 'pending' AND version = :expected
RETURNING version;
```

## Trade-offs

Optimistic checks avoid waits but amplify retries on hot rows.

## Verification Signals

Run two updates against version 7. Only one can create version 8.

## Anti-Patterns

Using a prior SELECT as proof that a later write is safe.
