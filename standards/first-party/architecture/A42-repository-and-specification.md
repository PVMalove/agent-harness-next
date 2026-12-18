---
id: A42
title: Repository and Specification
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A08
---
# Repository and Specification

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A08 · Persistence with an ORM](A08-persistence-orm.md)

Several use cases select aggregates by reusable criteria.

## Normative Rules

1. Start with the aggregate lifecycle rather than a generic CRUD
   interface.
2. Give the aggregate repository only the reads and mutations required
   to enforce invariants.

## Boundary Constraints

Use a specification when more than one query needs a named predicate.
Apply tenant scoping independently of the caller's filter.
Use a projection port when the caller needs only a read view.

## Example

```sql
SELECT id FROM invoices
WHERE tenant_id = :tenant AND paid_at IS NULL AND due_at < :cutoff
ORDER BY due_at, id LIMIT :page_size;
```

### Filtering before paging

#### Arrange

Insert records for two tenants with equal sort timestamps.
Make the first physical rows belong to the other tenant.

#### Exercise the boundary

Request two pages with an optional status filter.
Inspect where tenant restriction, ordering and the row limit execute.

#### Inspect the outcome

Concatenate returned IDs and compare with a scoped reference query.
Short pages can reveal filtering after materialization.

### S36 · C# — Specifications in EF Core

Build provider-translatable predicates from typed criteria.
Apply mandatory visibility filters before pagination.
Keep ordering deterministic and execute the composed query inside the
repository.

### A08 · Persistence with an ORM

When a bulk update bypasses the tracker, compare the expected version in
SQL and refresh or discard any tracked copy.
Keep conversions for owned values and identifiers in the adapter.

Compare the affected row count with the requested transition.
Verify a stale tracked entity cannot overwrite the new version during a
subsequent flush.

### Design review

Expose operations named for the aggregate.
Express selection as domain criteria and translate it inside
persistence.

Keep query providers and lazy enumerables inside adapters.
Return bounded materialized results.

Apply the same eligibility rule to fixtures and a real database.
Compare null handling, order and generated SQL.

## Trade-offs

A reusable specification reduces repeated filters but can hide expensive
joins.

## Verification Signals

Run the query on the real provider.
Check null ordering, translation, page limits and isolation when the
caller supplies an empty criterion.

## Anti-Patterns

Exposing a generic queryable repository to every caller.
