---
id: A27
title: Schema Migrations
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A21]
---
# Schema Migrations

## Scope

A schema changes during a rolling release.

## Normative Rules

1. Expand first, backfill in bounded batches and remove the old shape only after all readers migrate.

## Boundary Constraints

The owning service runs a serialized migration job. Repair a deployed migration with a forward change.

## Example

```sql
ALTER TABLE orders ADD COLUMN currency_code text;
-- Deploy dual writes before backfilling historical rows.
UPDATE orders SET currency_code = currency
WHERE id BETWEEN :lo AND :hi AND currency_code IS NULL;
```

## Trade-offs

Compatibility keeps rollback possible but temporarily increases storage and write work.

## Verification Signals

Run the previous and new binaries against the expanded schema and restart a partial backfill.

## Anti-Patterns

Renaming a required column before old instances drain.
