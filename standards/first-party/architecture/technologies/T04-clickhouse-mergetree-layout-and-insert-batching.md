---
id: T04
title: ClickHouse MergeTree Layout and Insert Batching
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [clickhouse]
tier: highload
maturity: theory-only
evidence: []
related:
  - A46
---
# ClickHouse MergeTree Layout and Insert Batching

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A46 · Read Models and Query Scaling](../A46-read-models-and-query-scaling.md)
- [T06 · PostgreSQL Logical Decoding and CDC Checkpoints](T06-postgresql-logical-decoding-and-cdc-checkpoints.md)
- [CH01 · ClickHouse Merge Pressure and Part Count](../databases/columnar/clickhouse/CH01-merge-pressure-and-part-count.md)
- [OB04 · Latency Histograms and Fleet Percentiles](../observability/OB04-latency-histograms-and-fleet-percentiles.md)

Use a column-oriented analytical projection for large
scans and aggregations.
Keep operation acceptance in the transactional
system.
Design the physical order from frequent filters and
the ingestion path from sustainable merge capacity.

## Normative Rules

- The table owner must choose a sorting key that
  groups rows read together.
- Use coarse partitions for lifecycle management.
- Batch inserts by rows, bytes and maximum delay.
- Establish how duplicate deliveries and late updates
  affect each aggregate.

## Boundary Constraints

The sparse primary index narrows the granules that
may contain a match.
ORDER BY does not enforce uniqueness.
Background merges combine parts asynchronously.
An acknowledged insert does not imply that all
duplicate versions have collapsed.

## Example

```sql
CREATE TABLE request_events (
  tenant UInt64, ts DateTime64(3, 'UTC'),
  event_id UUID, duration_ms UInt32
) ENGINE = MergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (tenant, ts, event_id);
```

Query by tenant and time range to use the leading
sort columns.
Inspect EXPLAIN indexes = 1 for the selected parts
and granules.
Compare bytes read for a tenant query and a
fleet-wide time query before adding another
projection.

### Implementation details

A stream of tiny inserts creates many parts even when
byte throughput is low.
Monitor active parts per partition and merge backlog.
Set a maximum batch wait so that sparse input does
not violate the freshness objective.

### Recovery procedure

Pause nonessential backfills when merge debt grows.
Increase batch size within the latency budget and let
part counts stabilize.
Reconcile event IDs against the ingestion ledger
before replaying uncertain batches into additive
aggregates.

## Trade-offs

Larger batches reduce part creation but increase
memory and visibility delay.
More projections improve selected reads while
increasing write cost.
A partition per tenant can fragment ingestion into
many small parts.

## Verification Signals

- Compare selected granules, read bytes, insert
  latency, active parts and oldest unmerged work.
- Repeat the same batch and verify the aggregate's
  declared duplicate semantics.
- Check retention against partition boundaries.

### Technical reference

[ClickHouse MergeTree Layout and Insert Batching — source documentation](https://clickhouse.com/docs/engines/table-engines/mergetree-family/mergetree)

## Anti-Patterns

- Treating ORDER BY as a uniqueness constraint.
- Running expensive forced merges on every ingest
  cycle instead of controlling the input batch rate.
