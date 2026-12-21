---
id: S07
title: C# — EF Core Migrations
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: core
maturity: reference
evidence:
  - repo: agent-harness-next
    path: standards/first-party/csharp/references/S07.cs.txt
    kind: code
implements:
  - A08
  - A27
related:
  - C06
---
# C# — EF Core Migrations

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A08 · Persistence with an ORM](../architecture/A08-persistence-orm.md)
- [A27 · Schema Migrations](../architecture/A27-schema-migrations.md)
- [S05 · EF Core Persistence](S05-efcore-persistence.md)
- [DB10 · Expand and Contract Migrations](../architecture/databases/DB10-expand-contract-migrations.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

An EF Core model evolves across releases.

## Implementation Rules

1. Generate migrations against the owning DbContext.
2. Review generated SQL and lock duration before deployment.
3. Run a dedicated migrator with schema privileges.
4. Isolate operations that require autocommit.

## Good Example

To replace a required column, add the replacement as nullable, deploy
compatible writers and backfill in batches.
Switch reads after verifying coverage and retire the old column after
rollback compatibility expires.

[View C# example for S07](references/S07.cs.txt)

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

Using EnsureCreated on a database managed by migrations.

## Verification

Exercise an empty database and an upgrade from the previous release.
Interrupt the backfill and check that resumed work skips completed rows.
