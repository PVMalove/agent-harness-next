---
id: SL01
title: SQLite Covering Indexes and Query Plans
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [sqlite]
tier: production
maturity: theory-only
evidence: []
related: [SL02, SL03, DB04]
---
# SQLite Covering Indexes and Query Plans

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Optimize a local range query that repeatedly sorts or
retrieves wide rows.
Capture the exact projection and parameter types used by
the embedded application.

### Related mechanisms

- [SL02 · SQLite BEGIN IMMEDIATE and Busy Handling](SL02-sqlite-begin-immediate-and-busy-handling.md)
- [SL03 · SQLite VACUUM and File Compaction](SL03-sqlite-vacuum-and-file-compaction.md)
- [DB04 · SQLite WAL and Single-Writer Capacity](../DB04-sqlite-wal-and-single-writer-capacity.md)

## Normative Rules

- Place equality keys before ordered columns.
- Include the stable tie breaker and only the payload
  needed for the hot lookup.
- Run the planner against representative data.
- Check collation and sort direction on both the query
  and index.

## Boundary Constraints

SQLite uses ordinary index columns to cover a query.
There is no SQL Server style INCLUDE clause.
Additional columns participate in key order.
A rowid table and a WITHOUT ROWID table can carry
different implicit key data.

## Example

```sql
CREATE INDEX notes_recent ON notes
  (owner_id, modified DESC, id DESC, title);
EXPLAIN QUERY PLAN
SELECT id, title FROM notes WHERE owner_id = 7
ORDER BY modified DESC, id DESC LIMIT 20;
```

Use an integer modification time and a stable primary
key in the fixture.
Look for a covering search and check whether a temporary
B-tree remains for sorting.
Plan text can vary by engine release.

### Diagnostics

Run the same query without title in the index.
Compare elapsed time and file pages after loading a
realistic distribution of title lengths.
Add long text rows to test whether covering still helps.

### Operational response

Refresh planner information through the maintenance
policy for the installed SQLite version.
Roll back the candidate if write cost grows
disproportionately.
Keep the previous index until the replacement has been
tested with all critical prefixes.

## Trade-offs

Covering avoids table lookups but copies payload into
the index.
Updating title now updates an extra structure.
Small tables can be faster to scan than to search
through an index.

## Verification Signals

- Check ordered results across tied modification times.
- Compare read latency, insertion time and page count
  before and after creation.
- Repeat using the driver integrated into the
  application.

### Reference

[SQLite Covering Indexes and Query Plans — technical documentation](https://sqlite.org/queryplanner.html)

## Anti-Patterns

- Parsing human-readable plan output as a permanent
  public API.
- Indexing an entire document body to avoid a handful of
  lookups.
