---
id: PG12
title: PostgreSQL WAL Retention and Replication Slots
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related: [PG13, T06]
---
# PostgreSQL WAL Retention and Replication Slots

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Bound disk consumption when a replication
consumer stalls on a primary.

### Related mechanisms

- [PG13 · PostgreSQL Point-in-Time Recovery](PG13-point-in-time-recovery.md)
- [T06 · PostgreSQL Logical Decoding and CDC Checkpoints](../../../technologies/T06-postgresql-logical-decoding-and-cdc-checkpoints.md)

## Normative Rules

- Assign each slot an owner.
- Track restart_lsn alongside available disk
  space.
- Set a recovery policy before imposing
  max_slot_wal_keep_size.

## Boundary Constraints

A slot can retain WAL while inactive.

A retention cap can invalidate a lagging slot at
checkpoint time.

It does not guarantee an immediate disk ceiling.

## Example

```sql
SELECT slot_name, active, wal_status,
 pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) AS retained
FROM pg_replication_slots;
```

Pause a disposable consumer during steady
writes.

A null restart position has no measurable
distance yet.

Compare the oldest required position with the
primary write rate.

### Decision table

| Observation | Action |
| --- | --- |
| Reader advances slowly | Estimate the catch-up rate |
| Slot reports lost | Start a new consistent copy |

### Operational response

Estimate time to exhaustion from free bytes and
net growth.

Resume the reader or provision capacity.

Rebuild a lost slot from a consistent snapshot.

## Trade-offs

Extra retention buys catch-up time at the cost
of primary storage.

Multiple slots can retain overlapping segments.

## Verification Signals

Compare the distance before and after catch-up.

Confirm continued delivery with a marker
transaction.

### Technical reference

[PostgreSQL WAL Retention and Replication Slots — www.postgresql.org](https://www.postgresql.org/docs/current/view-pg-replication-slots.html)

## Anti-Patterns

Summing per-slot distances as independent disk
allocations.
