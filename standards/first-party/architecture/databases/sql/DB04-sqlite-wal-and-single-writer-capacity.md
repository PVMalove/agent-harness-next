---
id: DB04
title: SQLite WAL and Single-Writer Capacity
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [sqlite]
tier: production
maturity: theory-only
evidence: []
related:
  - A44
---
# SQLite WAL and Single-Writer Capacity

## Scope

[N02 · Technology and Operations Reading Map](../../navigation/N02-reading-map.md)

- [A44 · Stateless Services](../../A44-stateless-services.md)
- [SD04 · Regional Disaster Recovery and Write Fencing](../../system-design/SD04-regional-disaster-recovery-and-write-fencing.md)
- [SL01 · SQLite Covering Indexes and Query Plans](sqlite/SL01-sqlite-covering-indexes-and-query-plans.md)
- [SL02 · SQLite BEGIN IMMEDIATE and Busy Handling](sqlite/SL02-sqlite-begin-immediate-and-busy-handling.md)
- [SL03 · SQLite VACUUM and File Compaction](sqlite/SL03-sqlite-vacuum-and-file-compaction.md)

An embedded service or edge process needs durable
state on one machine.
Choose SQLite only when one active writer per
database can sustain the required commit rate.

## Normative Rules

- The process must keep the database and WAL on
  compatible local storage.
- The application must bound write queues and
  transaction duration.
- Readers must close cursors before waiting on
  unrelated network activity.
- The deployer must check the SQLite library version
  and WAL fixes on each target.

## Boundary Constraints

WAL permits concurrent readers and a writer.
A long reader can prevent a checkpoint from advancing
far enough to recycle the log.
WAL does not provide a network filesystem protocol or
coordination across independent replicas.

## Example

```sql
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 250;
PRAGMA wal_checkpoint(PASSIVE);
```

Check that the first command returns wal.
Set the illustrative busy timeout on each applicable
connection and include waiting in the caller
deadline.
Observe log and checkpointed frame counts from the
last command outside a write transaction.

### Failure exercise

Start a reader and consume only the first row of a
large result.
Commit small batches from another connection.
Observe checkpoint progress and disk usage while the
reader holds its snapshot.

### Recovery and acceptance

Close the cursor and end the read transaction.
Repeat the checkpoint and confirm that progress
resumes.
A reusable WAL can retain its file size.
Inspect frames and disk headroom together.

## Trade-offs

Batching writes amortizes synchronization but
increases time spent holding the writer slot.
More writer threads can increase busy errors.
Move shared writes to a service database when
serialization no longer fits the latency target.

## Verification Signals

- Measure queue age, transaction time, busy responses
  and free space through a sustained burst.
- Restore a consistent backup made through the backup
  API and verify the last committed sequence.

### Technical reference

[SQLite WAL and Single-Writer Capacity — source documentation](https://sqlite.org/wal.html)

## Anti-Patterns

- Copying only the main file while committed pages
  remain in the WAL.
- Treating a longer busy timeout as additional write
  capacity.
