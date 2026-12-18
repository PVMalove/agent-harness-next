---
id: P07
title: Python — Alembic Migrations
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
    path: standards/first-party/python/references/P07.py.txt
    kind: code
implements:
  - A08
  - A27
related:
  - C06
---
# Python — Alembic Migrations

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A08 · Persistence with an ORM](../architecture/A08-persistence-orm.md)
- [A27 · Schema Migrations](../architecture/A27-schema-migrations.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P05 · Asynchronous SQLAlchemy Mapping](P05-sqlalchemy-orm.md)

A service upgrades its own SQLAlchemy schema.

## Implementation Rules

1. Place env.py and revisions under the owning infrastructure database
   adapter.
2. Import every mapped table before assigning target_metadata.
3. Use an async connection with run_sync to configure the Alembic
   context.
4. Run upgrades from a dedicated migrator process and keep DDL
   privileges out of API and worker settings.

## Good Example

An expansion adds a nullable field first.
The next deployment backfills in restartable batches.
A later revision enforces constraints after the previous release no
longer produces incomplete rows.
Keep separate histories for independently migrated stores.

[View Python example for P07](references/P07.py.txt)

### Rolling schema upgrade

#### Arrange

Load rows written by the previous binary.
Add the new field while leaving old readers and writers running.

#### Exercise the boundary

Pause the backfill halfway and deploy the new reader.
Exercise both populated and missing values and roll back the reader.

#### Inspect the outcome

Resume from the last completed range.
Remove the old representation only when older writers and rollback
images no longer require it.

### A08 · Persistence with an ORM

When a bulk update bypasses the tracker, compare the expected version in
SQL and refresh or discard any tracked copy.
Keep conversions for owned values and identifiers in the adapter.

Compare the affected row count with the requested transition.
Verify a stale tracked entity cannot overwrite the new version during a
subsequent flush.

### A27 · Schema Migrations

Run one migrator under separate DDL credentials.
Track applied revisions.
Keep operations such as PostgreSQL CREATE INDEX CONCURRENTLY outside a
transaction block and verify the index state after interruption.

Interrupt a backfill after a committed batch.
Restart it and compare old and new reads.
Verify runtime accounts cannot run the migration themselves.

### Review against A08

Choose a persistence strategy per operation.
Reconstitute an aggregate for an invariant-bearing transition.
Use a direct projection for a read and a conditional statement for a
single guarded mutation.

Explicit projections reduce hidden reads but require maintenance when
fields change.

## Anti-Pattern

Calling create_all on every API startup to hide drift.

## Verification

Inspect alembic heads and resolve unintended forks.
Upgrade an empty database and a copy of the previous schema.
Run alembic check after both and test the prior reader against the
expansion.
