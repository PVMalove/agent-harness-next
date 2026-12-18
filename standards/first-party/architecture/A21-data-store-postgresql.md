---
id: A21
title: PostgreSQL as a System of Record
audience: [architect, code-review]
languages: [any]
technologies: [postgresql]
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A11]
---
# PostgreSQL as a System of Record

## Scope

A service stores authoritative records in PostgreSQL.

## Normative Rules

1. Give the service its own database or protected schema.
2. Select isolation from the invariant and index the actual predicate and order.

## Boundary Constraints

Only the owner runs DDL. Other services must use contracts instead of cross-schema writes.

## Example

```sql
CREATE INDEX orders_customer_recent
ON orders (customer_id, created_at DESC, id DESC);
```

## Trade-offs

Stronger isolation can abort transactions. Retry the whole operation only when safe.

## Verification Signals

Inspect a representative query plan and race two inserts for the same business key. Expect one winner.

## Anti-Patterns

Granting every service write access to a shared public schema.
