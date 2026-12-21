---
id: SL02
title: SQLite BEGIN IMMEDIATE and Busy Handling
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [sqlite]
tier: production
maturity: theory-only
evidence: []
related: [DB04, SL01, SL03]
---
# SQLite BEGIN IMMEDIATE and Busy Handling

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Start a short read-modify-write operation when the process
must acquire writer access before basing a decision on the
current snapshot.
Use ordinary reads for operations that never write.

### Related mechanisms

- [DB04 · SQLite WAL and Single-Writer Capacity](../DB04-sqlite-wal-and-single-writer-capacity.md)
- [SL01 · SQLite Covering Indexes and Query Plans](SL01-sqlite-covering-indexes-and-query-plans.md)
- [SL03 · SQLite VACUUM and File Compaction](SL03-sqlite-vacuum-and-file-compaction.md)

## Normative Rules

- Use one connection for the entire transaction.
- Set a bounded busy policy for that connection.
- Acquire the writer slot before reading mutable state.
- Release it before waiting for another process or network
  operation.

## Boundary Constraints

BEGIN IMMEDIATE can fail with SQLITE_BUSY when another
writer is active.
A deferred read can also fail when upgrading to a write
against a stale WAL snapshot.
A busy timeout cannot make an obsolete snapshot current.

## Example

```sql
PRAGMA busy_timeout = 200;
BEGIN IMMEDIATE;
UPDATE stock SET available = available - 1
WHERE id = 7 AND available > 0;
SELECT changes();
COMMIT;
```

The successful path changes one row.
If changes returns zero, treat the condition as a rejected
reservation and roll back dependent work.
For a single independent update autocommit may already
provide the required atomicity.

### Diagnostics

Open two connections on a temporary file.
Hold an immediate transaction in the first.
Attempt BEGIN IMMEDIATE in the second and record the error
and wait duration.
Release the first and retry within the remaining deadline.

### Operational response

If BEGIN failed there may be no new transaction to roll
back.
Inspect connection state.
When a read snapshot cannot be upgraded, end that
transaction and reevaluate the entire decision in a fresh
one.
In rollback journal mode an active reader can block COMMIT.
If COMMIT returns SQLITE_BUSY, the transaction stays active.
Retry COMMIT within the deadline or explicitly roll back.
Do not execute the decrement again in the active transaction.

Hold a read transaction on another connection during COMMIT.
Release the reader and retry COMMIT on the original connection.
Check that the stock count changed exactly once.

## Trade-offs

Early acquisition avoids a late upgrade failure but
prevents other writers from starting.
Long computations inside the writer slot can dominate
end-to-end latency.

## Verification Signals

- Measure writer wait, busy failures and committed changes
  under parallel tasks.
- Verify that a cancelled operation leaves no open
  transaction and that the next connection can acquire the
  writer slot.

### Reference

[SQLite BEGIN IMMEDIATE and Busy Handling — technical documentation](https://sqlite.org/lang_transaction.html)

## Anti-Patterns

- Applying BEGIN IMMEDIATE to every read.
- Treating a longer busy timeout as a solution to
  unbounded writer queues.
