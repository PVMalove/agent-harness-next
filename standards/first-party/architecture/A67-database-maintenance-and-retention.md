---
id: A67
title: Database Maintenance and Retention
audience: [architect, code-review]
languages: [any]
technologies: [postgresql]
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A21]
---
# Database Maintenance and Retention

## Scope

High churn creates dead tuples and large delivery tables.

## Normative Rules

1. Monitor dead tuples, transaction age and vacuum lag.
2. Prune completed records in short indexed batches after the replay horizon.

## Boundary Constraints

Protect active leases and pending rows. Tune fillfactor and autovacuum per table from observed update patterns.

## Example

```sql
DELETE FROM outbox WHERE id IN (
  SELECT id FROM outbox WHERE state = 'sent' AND sent_at < :cutoff
  ORDER BY sent_at, id LIMIT 500 FOR UPDATE SKIP LOCKED
);
```

## Trade-offs

Lower fillfactor reserves space for HOT updates but increases table size.

## Verification Signals

Run cleanup twice while publishing. Inspect oldest pending age, dead tuples and transaction duration.

## Anti-Patterns

Deleting all inbox rows nightly regardless of replay retention.
