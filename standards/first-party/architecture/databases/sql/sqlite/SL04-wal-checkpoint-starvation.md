---
id: SL04
title: SQLite WAL Checkpoint Starvation
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [sqlite]
tier: production
maturity: theory-only
evidence: []
related: [DB04, SL02]
---
# SQLite WAL Checkpoint Starvation

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Find why a SQLite WAL keeps growing while
writers continue to commit.

### Related mechanisms

- [DB04 · SQLite WAL and Single-Writer Capacity](../DB04-sqlite-wal-and-single-writer-capacity.md)
- [SL02 · SQLite BEGIN IMMEDIATE and Busy Handling](SL02-sqlite-begin-immediate-and-busy-handling.md)

## Normative Rules

- Confirm WAL mode.
- Bound cursor and read transaction
  lifetimes.
- Sample checkpoint progress on a separate
  connection during representative writes.

## Boundary Constraints

A checkpoint must preserve frames needed by
active snapshots.

A successful passive attempt can still leave
frames outstanding.

## Example

```sql
PRAGMA journal_mode;
PRAGMA wal_checkpoint(PASSIVE);
```

Hold a read transaction open after fetching
a row.

Commit small updates from another
connection.

Compare the log frame count with the number
of checkpointed frames.

### Decision table

| Observation | Action |
| --- | --- |
| Frames lag while readers persist | Find the oldest open cursor |
| Frames caught up but file stays large | Check reuse before truncating |

### Operational response

Finish outstanding statements and close the
reader transaction.

Repeat the passive checkpoint.

Schedule truncation only when an exclusive
opportunity is acceptable.

## Trade-offs

Frequent checkpoints bound recovery work but
can increase write latency.

File capacity can remain allocated for
reuse.

## Verification Signals

Confirm that frames catch up after readers
leave.

Measure subsequent WAL reuse independently
from physical file size.

### Technical reference

[SQLite WAL Checkpoint Starvation — sqlite.org](https://sqlite.org/wal.html)

## Anti-Patterns

Deleting the WAL file while the database is
open.
