---
id: P05
title: Python — Asynchronous SQLAlchemy Mapping
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P05.py.txt
    kind: code
implements:
  - A08
related:
  - C06
---
# Python — Asynchronous SQLAlchemy Mapping

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A08 · Persistence with an ORM](../architecture/A08-persistence-orm.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P06 · Unit of Work with SQLAlchemy](P06-unit-of-work-sqlalchemy.md)
- [P07 · Alembic Migrations](P07-migrations-alembic.md)

SQLAlchemy maps rows for an asynchronous operation.

## Implementation Rules

1. Define one DeclarativeBase per mapping set.
2. Use Mapped and mapped_column for nullability, identity and keys.
3. Scope AsyncSession to one operation.
4. Translate persistent rows into domain values or read DTOs before
   returning.
5. Use populate_existing only after flushing changes that must survive
   the refresh.

## Good Example

A refreshed row can replace an instance already present in the identity
map.
Load relationships explicitly or project only required columns.
A returned DTO must not access a lazy relationship during JSON
serialization.

[View Python example for P05](references/P05.py.txt)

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

### A08 · Persistence with an ORM

When a bulk update bypasses the tracker, compare the expected version in
SQL and refresh or discard any tracked copy.
Keep conversions for owned values and identifiers in the adapter.

Compare the affected row count with the requested transition.
Verify a stale tracked entity cannot overwrite the new version during a
subsequent flush.

### Review against A08

Choose a persistence strategy per operation.
Reconstitute an aggregate for an invariant-bearing transition.
Use a direct projection for a read and a conditional statement for a
single guarded mutation.

Explicit projections reduce hidden reads but require maintenance when
fields change.

### Regression check

Change a row through another connection and refresh it in a new visible
snapshot.
Verify that serialization after close runs no SQL.

## Anti-Pattern

Sharing one session across asyncio.gather tasks or triggering lazy IO in
a serializer.

## Verification

Read a row twice across a committed concurrent change in a visible
snapshot.
Confirm the refreshed values.
Close the session before serializing and check SQL counts for one and
many rows.
