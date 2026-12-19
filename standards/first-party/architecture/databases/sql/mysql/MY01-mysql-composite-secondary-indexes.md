---
id: MY01
title: MySQL Composite Secondary Indexes
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mysql]
tier: production
maturity: theory-only
evidence: []
related: [MY02, DB01, PG01]
---
# MySQL Composite Secondary Indexes

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Build an InnoDB secondary index from the SQL emitted by the
application.
Start with frequent equality filters, the first range and the
required ordering.
Include the primary key width in the storage estimate.

### Related mechanisms

- [MY02 · InnoDB Locking Reads with FOR UPDATE](MY02-innodb-locking-reads-with-for-update.md)
- [DB01 · MySQL InnoDB Deadlocks and Transaction Replay](../DB01-mysql-innodb-deadlocks-and-transaction-replay.md)
- [PG01 · PostgreSQL Multicolumn B-Tree Indexes](../postgresql/PG01-postgresql-multicolumn-b-tree-indexes.md)

## Normative Rules

- List the query prefixes that must remain efficient.
- Use compatible column types and collations.
- Test the most selective and least selective parameter
  values.
- Measure updates to every indexed field before accepting the
  new layout.

## Boundary Constraints

A composite index on tenant_id, state and created_at can
support leading prefixes.
A query on state alone lacks that leading restriction.
Secondary entries also carry the clustered primary key, so a
wide primary key affects many indexes.

## Example

```sql
CREATE INDEX orders_queue ON orders
  (tenant_id, state, created_at, id);
EXPLAIN ANALYZE SELECT id FROM orders
WHERE tenant_id = 7 AND state = 'ready'
ORDER BY created_at, id LIMIT 30;
```

Run the probe against representative nonproduction data
because it executes the read.
Compare the range scan and sort steps.
Check the actual number of records examined before the limit
can stop the scan.

### Diagnostics

Remove the state predicate in a comparison query.
The index now orders multiple states before time.
Observe whether a separate sort appears.
Compare an alternative index on tenant_id, created_at and id
for that access path.

### Operational response

Before retiring a redundant index, review uniqueness and
foreign key requirements.
Test plan changes with an invisible candidate where supported.
Restore visibility if an important query regresses.
Invisible indexes still incur maintenance cost.

## Trade-offs

A longer key can eliminate lookups but consumes buffer pool
space.
Multiple overlapping indexes increase insert and purge work.
Choose from a measured workload rather than an individual
plan.

## Verification Signals

- Record rows examined per returned row, insert latency and
  index size.
- Test tied timestamps and a tenant with many historical
  states.
- Confirm the query returns an identical ordered page.

### Reference

[MySQL Composite Secondary Indexes — technical documentation](https://dev.mysql.com/doc/refman/8.4/en/multiple-column-indexes.html)

## Anti-Patterns

- Assuming separate indexes preserve a composite ordering.
- Ignoring the implicit primary key cost when estimating
  secondary storage.
