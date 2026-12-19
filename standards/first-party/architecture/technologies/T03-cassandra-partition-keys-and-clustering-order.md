---
id: T03
title: Cassandra Partition Keys and Clustering Order
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [cassandra]
tier: highload
maturity: theory-only
evidence: []
related:
  - A58
---
# Cassandra Partition Keys and Clustering Order

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A47 · Consistency Model](../A47-consistency-model.md)
- [A58 · Sharding and Partitioning](../A58-sharding-and-partitioning.md)
- [CS01 · Cassandra Consistency Levels](../databases/nosql/cassandra/CS01-consistency-levels.md)
- [DB06 · DynamoDB Hot Keys and Write Distribution](../databases/nosql/DB06-dynamodb-hot-keys-and-write-distribution.md)

Design a table for a specific ordered lookup before
choosing partition keys.
Start from the maximum write rate of one owner and the
number of partitions that a single read may contact.

## Normative Rules

- The schema must bind every partition component in
  the primary read.
- Cluster rows in the order needed by the query.
- Define a retention window and a bound on rows and
  bytes per partition.
- Keep independently queried access paths in
  separately maintained tables when necessary.

## Boundary Constraints

A clustering key orders rows within one partition.
It does not distribute a hot partition across the
cluster.
Replication provides additional copies while the
partition key determines placement.
Changing bucket size requires compatible readers for
earlier data.

## Example

```sql
CREATE TABLE events_by_owner (
  owner_id uuid, day date, event_id timeuuid, body text,
  PRIMARY KEY ((owner_id, day), event_id)
) WITH CLUSTERING ORDER BY (event_id DESC);
```

Bind owner_id and day, restrict the event_id range and
apply a page limit.
Store UTC dates consistently with the event timestamp.
Use a stable event ID across retries.
A new generated ID per attempt would create duplicate
rows.

### Implementation details

At 100 writes per second a single day can contain
8640000 rows for one owner.
Multiply by measured row size before selecting a day
bucket.
Test shorter buckets or a deterministic suffix for
skewed owners and bound the merge fan-out.

### Recovery procedure

Introduce a bucket scheme version in the routing
metadata.
Read both versions during migration and deduplicate by
event ID.
Backfill at a rate that leaves room for compaction and
foreground reads.
Retire the earlier route after validation.

## Trade-offs

More buckets distribute writes but make ordered reads
more expensive.
TTL expiry can increase tombstone scanning.
Evaluate read and write consistency levels against the
replication topology and required visibility.

## Verification Signals

- Inspect partition size percentiles, tombstones
  scanned, read latency and pending compactions.
- Exercise the largest owner and a midnight boundary.
- Compare the merged result with the source by ID and
  ordering.

### Technical reference

[Cassandra Partition Keys and Clustering Order — source documentation](https://cassandra.apache.org/doc/latest/cassandra/developing/data-modeling/intro.html)

## Anti-Patterns

- Using filtering to compensate for an incompatible
  primary key.
- Assuming a day bucket automatically bounds a burst
  from one exceptionally busy owner.
