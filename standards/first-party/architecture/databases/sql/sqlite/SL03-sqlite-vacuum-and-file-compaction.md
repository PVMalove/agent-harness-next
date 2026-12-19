---
id: SL03
title: SQLite VACUUM and File Compaction
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [sqlite]
tier: production
maturity: theory-only
evidence: []
related: [DB04, SL02, PG04]
---
# SQLite VACUUM and File Compaction

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Compact a local database after a large purge when returning
space to the filesystem matters.
Inspect reusable pages before scheduling a rewrite on a device
with limited storage.

### Related mechanisms

- [DB04 · SQLite WAL and Single-Writer Capacity](../DB04-sqlite-wal-and-single-writer-capacity.md)
- [SL02 · SQLite BEGIN IMMEDIATE and Busy Handling](SL02-sqlite-begin-immediate-and-busy-handling.md)
- [PG04 · PostgreSQL VACUUM and Dead Tuple Reuse](../postgresql/PG04-postgresql-vacuum-and-dead-tuple-reuse.md)

## Normative Rules

- Record the database size, page size, free page count and
  available disk.
- Finish active statements and transactions.
- Take a consistent backup.
- Schedule the rewrite outside the latency-sensitive path and
  verify application identity columns.

## Boundary Constraints

SQLite VACUUM rebuilds the database.
It can require up to about twice the original file size in free
space.
It may change rowids for tables without an explicit INTEGER
PRIMARY KEY.
A WAL checkpoint serves a different purpose.

## Example

```sql
PRAGMA page_size;
PRAGMA page_count;
PRAGMA freelist_count;
VACUUM;
PRAGMA integrity_check;
PRAGMA freelist_count;
```

Execute outside an open transaction after closing cursors.
Multiply free pages by page size to estimate space already
reusable inside the database.
Preserve application IDs and compare record counts before and
after the rewrite.

### Diagnostics

On a disposable copy delete most rows and commit.
Compare the main file and WAL size separately.
Check that free pages rose before compaction.
Test concurrent access restrictions using a second connection.

### Operational response

For a separate compact snapshot consider VACUUM INTO with a new
controlled destination.
Validate the output before switching files.
Keep the original database until the replacement is closed,
checked and backed up.

## Trade-offs

A rewrite returns space but increases I/O and writer
interruption.
If the workload immediately regrows, retaining reusable pages
can save work.
Incremental reclamation requires a compatible auto_vacuum mode.

## Verification Signals

- Verify integrity_check returns ok and key-based lookups still
  resolve.
- Check required temporary headroom and elapsed lock time.
- Reopen through the application driver before accepting the
  compacted file.

### Reference

[SQLite VACUUM and File Compaction — technical documentation](https://sqlite.org/lang_vacuum.html)

## Anti-Patterns

- Running VACUUM on every delete.
- Persisting implicit rowids as external identifiers or copying
  a live main file without its WAL state.
