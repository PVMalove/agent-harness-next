---
id: CH01
title: ClickHouse Merge Pressure and Part Count
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [clickhouse]
tier: production
maturity: theory-only
evidence: []
related: [MY06, T04]
---
# ClickHouse Merge Pressure and Part Count

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Diagnose delayed MergeTree inserts when
part creation outpaces background
merges.

### Related mechanisms

- [MY06 · InnoDB Buffer Pool Pressure](../../sql/mysql/MY06-buffer-pool-pressure.md)
- [T04 · ClickHouse MergeTree Layout and Insert Batching](../../../technologies/T04-clickhouse-mergetree-layout-and-insert-batching.md)

## Normative Rules

- Measure active parts by partition.
- Record insert batch sizes and
  partition fan-out.
- Check free space and merge throughput
  before increasing limits.

## Boundary Constraints

Each insert can create parts in several
partitions.

Ordinary background merges do not
combine parts across partition
boundaries.

## Example

```sql
SELECT partition, count(), sum(bytes_on_disk)
FROM system.parts WHERE active AND database = 'app'
AND table = 'events' GROUP BY partition ORDER BY count() DESC;
```

Send the same rows as small requests
and as larger batches.

Hold partition distribution constant.

Compare new part counts and insert
latency over equal windows.

### Decision table

| Observation | Action |
| --- | --- |
| Many small parts per partition | Batch writes per destination |
| Large merges stall | Check disk and background capacity |

### Operational response

Inspect system.merges and disk
saturation.

Coalesce inserts upstream and limit
parallel senders until the backlog
drains.

## Trade-offs

Larger batches reduce metadata work but
increase buffering delay and memory per
producer.

## Verification Signals

Check that active parts stabilize
during steady ingestion and fall after
a burst.

Reconcile accepted row counts.

### Technical reference

[ClickHouse Merge Pressure and Part Count — clickhouse.com](https://clickhouse.com/docs/reference/system-tables/parts)

## Anti-Patterns

Scheduling OPTIMIZE FINAL after every
insert to hide excess part creation.
