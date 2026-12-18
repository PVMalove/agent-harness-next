---
id: A08
title: Persistence with an ORM
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A11]
---
# Persistence with an ORM

## Scope

An ORM maps stored rows to domain state.

## Normative Rules

1. Map persistence details inside the adapter.
2. Use an atomic conditional update or a lock for contested state.

## Boundary Constraints

A repository must finish loading data before it returns a domain object.

## Example

```sql
UPDATE stock SET available = available - :qty
WHERE sku = :sku AND :qty > 0 AND available >= :qty
RETURNING available;
```

## Trade-offs

Explicit projections reduce hidden reads but require maintenance when fields change.

## Verification Signals

Close the session and enumerate every returned item. Check that no SQL runs.

## Anti-Patterns

Loading each line through a lazy property during serialization.
