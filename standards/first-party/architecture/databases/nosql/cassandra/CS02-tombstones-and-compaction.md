---
id: CS02
title: Cassandra Tombstones and Compaction
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [cassandra]
tier: production
maturity: theory-only
evidence: []
related: [CS01, T03]
---
# Cassandra Tombstones and Compaction

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Control read cost and deletion safety
for expiring Cassandra partitions.

### Related mechanisms

- [CS01 · Cassandra Consistency Levels](CS01-consistency-levels.md)
- [T03 · Cassandra Partition Keys and Clustering Order](../../../technologies/T03-cassandra-partition-keys-and-clustering-order.md)

## Normative Rules

- Record TTL distribution and repair
  cadence.
- Bound the range scanned per partition.
- Coordinate deletion grace with replica
  outage and repair limits.

## Boundary Constraints

A deletion marker must outlive stale
replicas that could reintroduce old
data.

Grace expiry alone does not remove
tombstones immediately.

## Example

```text
nodetool tablestats app.events
nodetool compactionstats
```

Load time buckets with short-lived
events.

Compare a recent bucket with an expired
bucket during the same compaction
window.

Inspect tombstones scanned per read.

### Decision table

| Observation | Action |
| --- | --- |
| Old buckets dominate reads | Narrow the partition range |
| Deletion markers persist after grace | Check compaction overlap and repair |

### Operational response

Check overlapping SSTables and repair
history.

Reduce scans over expired buckets before
increasing warning thresholds.

Recover stale replicas under the repair
policy.

## Trade-offs

Longer grace improves repair tolerance
but retains deletion metadata and
increases scan cost.

## Verification Signals

Delete a known key with one replica
offline in a lab.

Repair before grace expires and verify
the value stays absent after compaction.

### Technical reference

[Cassandra Tombstones and Compaction — cassandra.apache.org](https://cassandra.apache.org/doc/latest/cassandra/managing/operating/compaction/tombstones.html)

## Anti-Patterns

Reducing gc_grace_seconds only to
silence read warnings.
