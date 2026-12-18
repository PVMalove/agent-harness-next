---
id: T06
title: PostgreSQL Logical Decoding and CDC Checkpoints
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [postgresql]
tier: highload
maturity: theory-only
evidence: []
related:
  - A10
---
# PostgreSQL Logical Decoding and CDC Checkpoints

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [BR02 · Kafka Replay and External Side Effects](../brokers/BR02-kafka-replay-and-external-side-effects.md)
- [T07 · Flink Event Time and Watermark Progress](T07-flink-event-time-and-watermark-progress.md)

Stream committed changes from PostgreSQL into a
projection using a logical replication slot.
Plan the initial snapshot, durable checkpoint and
recovery of retained WAL as one protocol.

See [A10 · Outbox, Inbox and Idempotency](../A10-outbox-inbox-idempotency.md).

## Normative Rules

- The operator must provision logical replication
  capacity and a dedicated identity.
- The consumer must persist a source position only after
  the corresponding transaction is durable downstream.
- Track slot ownership and retained WAL even when the
  consumer is stopped.

## Boundary Constraints

A slot can retain WAL while idle and can resend earlier
changes after a crash.
The sink must handle replay.
Separate the position required to restart decoding from
the position the consumer has confirmed.
A slot is not an independent backup.

## Example

```sql
SELECT slot_name, active, restart_lsn, confirmed_flush_lsn,
       pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) AS retained
FROM pg_replication_slots
WHERE slot_type = 'logical';
```

The query estimates the byte distance on a primary.
A missing restart position needs separate
interpretation.
For bootstrap coordinate the exported snapshot and
consistent position through the replication protocol.
Import the snapshot while it remains valid and retain
the change stream during copying.

### Implementation details

Apply inserts, updates and deletes in transaction order.
Check replica identity for tables where updates or
deletes need prior keys.
Use a stable change identity within the transaction
because a commit position alone can cover multiple rows.

### Recovery procedure

Stop the consumer immediately after sink commit and
before feedback.
Verify idempotent replay.
If required WAL has been removed, rebuild from a
coordinated snapshot and reconcile before switching
readers.
Never advance a slot merely to suppress a disk alert.

## Trade-offs

Long recovery windows consume disk.
Limiting retained WAL protects the primary but can force
full resynchronization.
Large transactions can delay downstream visibility and
require additional buffering.

## Verification Signals

- Measure retained bytes, WAL creation rate, apply rate
  and oldest unapplied commit.
- Calculate time to storage exhaustion under peak
  writes.
- Test schema changes and confirm the failover procedure
  preserves or rebuilds slot state.

### Technical reference

[PostgreSQL Logical Decoding and CDC Checkpoints — source documentation](https://www.postgresql.org/docs/current/logicaldecoding-explanation.html)

## Anti-Patterns

- Taking an unrelated snapshot and starting capture
  later.
- Confirming progress when records only entered a
  volatile client buffer.
