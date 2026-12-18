---
id: A42
title: Repository and Specification
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A08]
---
# Repository and Specification

## Scope

Several use cases select aggregates by reusable criteria.

## Normative Rules

1. Expose operations named for the aggregate.
2. Express selection as domain criteria and translate it inside persistence.

## Boundary Constraints

Keep query providers and lazy enumerables inside adapters. Return bounded materialized results.

## Example

```sql
SELECT id FROM invoices
WHERE tenant_id = :tenant AND paid_at IS NULL AND due_at < :cutoff
ORDER BY due_at, id LIMIT :page_size;
```

## Trade-offs

A reusable specification reduces repeated filters but can hide expensive joins.

## Verification Signals

Apply the same eligibility rule to fixtures and a real database. Compare null handling, order and generated SQL.

## Anti-Patterns

Exposing a generic queryable repository to every caller.
