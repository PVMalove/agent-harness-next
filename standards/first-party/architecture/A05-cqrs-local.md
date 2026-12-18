---
id: A05
title: Local CQRS
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A46]
---
# Local CQRS

## Scope

A service offers both state changes and lookups.

## Normative Rules

1. Give each command one handler.
2. Return read projections from queries and start with one database.

## Boundary Constraints

Keep command authorization and invariant checks on the write path. A query cannot trigger a state change.

## Example

```sql
-- Read projection only
SELECT id, total_cents FROM orders WHERE customer_id = :customer;
```

## Trade-offs

A separate read database needs a lag policy and a rebuild procedure.

## Verification Signals

Run the order summary query with read-only credentials. Compare results with a committed command.

## Anti-Patterns

Adding a universal message dispatcher for two local function calls.
