---
id: A27
title: Schema Migrations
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
  - A21
---
# Schema Migrations

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [DO03 · Kubernetes Rolling Capacity and Rollback](devops/DO03-kubernetes-rolling-capacity-and-rollback.md)
- [A21 · PostgreSQL as a System of Record](A21-data-store-postgresql.md)

A schema changes during a rolling release.

## Normative Rules

1. Plan expansion, data movement, compatibility and contraction as
   separate release steps.
2. Record which executable can read each schema version and the last
   safe code rollback.

## Boundary Constraints

Run one migrator under separate DDL credentials.
Track applied revisions.
Keep operations such as PostgreSQL CREATE INDEX CONCURRENTLY outside a
transaction block and verify the index state after interruption.

## Example

```sql
ALTER TABLE orders ADD COLUMN currency_code text;
-- Deploy dual writes before backfilling historical rows.
UPDATE orders SET currency_code = currency
WHERE id BETWEEN :lo AND :hi AND currency_code IS NULL;
```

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

### S07 · C# — EF Core Migrations

Generate migrations against the owning DbContext.
Review generated SQL and lock duration before deployment.
Run a dedicated migrator with schema privileges.
Isolate operations that require autocommit.

### P07 · Python — Alembic Migrations

Place env.py and revisions under the owning infrastructure database
adapter.
Import every mapped table before assigning target_metadata.
Use an async connection with run_sync to configure the Alembic context.
Run upgrades from a dedicated migrator process and keep DDL privileges
out of API and worker settings.

### C14 · Production Rollout Checklist

Pin the tested digest.
Compare Docker targets, Helm workloads, network policy and CI jobs for
every host.
Check separate DDL and DML identities, webhook secrets, active consumers
and rate limits.
Run migration before the new replicas take traffic.

## Trade-offs

Compatibility keeps rollback possible but temporarily increases storage
and write work.

## Verification Signals

Interrupt a backfill after a committed batch.
Restart it and compare old and new reads.
Verify runtime accounts cannot run the migration themselves.

## Anti-Patterns

Renaming a required column before old instances drain.
