---
id: A08
title: Persistence with an ORM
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
  - A11
---
# Persistence with an ORM

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A11 · Concurrency Control](A11-concurrency-control.md)

An ORM maps stored rows to domain state.

## Normative Rules

1. Choose a persistence strategy per operation.
2. Reconstitute an aggregate for an invariant-bearing transition.
3. Use a direct projection for a read and a conditional statement for a
   single guarded mutation.

## Boundary Constraints

When a bulk update bypasses the tracker, compare the expected version in
SQL and refresh or discard any tracked copy.
Keep conversions for owned values and identifiers in the adapter.

## Example

```sql
UPDATE stock SET available = available - :qty
WHERE sku = :sku AND :qty > 0 AND available >= :qty
RETURNING available;
```

### Concurrent price edits

#### Arrange

Open two sessions on the same price row.
Load the same version and assign different prices.

#### Exercise the boundary

Commit the first change and inspect the predicate used for the second
update.
Keep the stale session open for comparison.

#### Inspect the outcome

Read from a third session.
The first price remains until a fresh business decision authorizes
another write.

### S05 · C# — EF Core Persistence

Keep EF mappings in infrastructure.
Map domain IDs explicitly and configure concurrency tokens on mutable
rows.
Load tracked state for changes and project reads directly into response
fields.

### P05 · Python — Asynchronous SQLAlchemy Mapping

Define one DeclarativeBase per mapping set.
Use Mapped and mapped_column for nullability, identity and keys.
Scope AsyncSession to one operation.
Translate persistent rows into domain values or read DTOs before
returning.
Use populate_existing only after flushing changes that must survive the
refresh.

### S07 · C# — EF Core Migrations

Generate migrations against the owning DbContext.
Review generated SQL and lock duration before deployment.
Run a dedicated migrator with schema privileges.
Isolate operations that require autocommit.

## Trade-offs

Explicit projections reduce hidden reads but require maintenance when
fields change.

## Verification Signals

Compare the affected row count with the requested transition.
Verify a stale tracked entity cannot overwrite the new version during a
subsequent flush.

## Anti-Patterns

Loading each line through a lazy property during serialization.
