---
id: PG10
title: PostgreSQL Range Partitioning and Pruning
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related: [A58, A67, PG06]
---
# PostgreSQL Range Partitioning and Pruning

## Scope

Partition a large time series when common filters and
retention align with time boundaries.
Estimate the number of active partitions per query before
changing the physical layout.

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

### Related mechanisms

- [A58 · Sharding and Partitioning](../../../A58-sharding-and-partitioning.md)
- [A67 · Database Maintenance and Retention](../../../A67-database-maintenance-and-retention.md)
- [PG06 · PostgreSQL ANALYZE and Column Statistics](PG06-postgresql-analyze-and-column-statistics.md)

## Normative Rules

- Choose one time convention and use half-open bounds.
- Provision the next partition before the first write
  reaches it.
- Include the partition key in a parent-level primary key.
- Design independent lookup support for queries without the
  time key.

## Boundary Constraints

Partition pruning excludes irrelevant children using
partition bounds.
An index helps find rows inside a selected child.
Neither feature guarantees the other.
A uniqueness rule that spans time ranges may need a separate
identity registry.

## Example

```sql
CREATE TABLE events (
  ts timestamptz NOT NULL, id bigint NOT NULL,
  PRIMARY KEY (ts, id)
) PARTITION BY RANGE (ts);
CREATE TABLE events_2026_01 PARTITION OF events
FOR VALUES FROM ('2026-01-01 00:00+00')
TO ('2026-02-01 00:00+00');
```

The lower bound belongs to January.
The upper bound must route to another partition.
Query with direct comparisons on ts using compatible
parameter types.
Avoid wrapping the partition key in a function unless the
plan proves pruning.

### Diagnostics

Inspect EXPLAIN for selected child relations and runtime
pruning.
Compare one day with a cross-month interval.
Measure planning time at the projected partition count.
Test late writes after a retention cutoff.

### Operational response

Before detaching a child, check references, outstanding
writes and recovery requirements.
Archive and validate the detached data before disposal.
Schedule lock-sensitive maintenance independently of request
processing.

## Trade-offs

Smaller partitions narrow maintenance units but increase
metadata and planning overhead.
A default partition can capture unexpected data while
complicating attachment of new ranges.

## Verification Signals

- Insert rows at both boundaries and across time zones.
- Check the selected leaf and the unique key behavior.
- Confirm that missing future partitions trigger an alert
  before ingestion fails.

### Reference

[PostgreSQL Range Partitioning and Pruning — technical documentation](https://www.postgresql.org/docs/current/ddl-partitioning.html)

## Anti-Patterns

- Using one partition per request or tenant without
  measuring catalog growth.
- Treating local partitions as independent database servers.
