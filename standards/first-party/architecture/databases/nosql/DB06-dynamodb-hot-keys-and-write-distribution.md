---
id: DB06
title: DynamoDB Hot Keys and Write Distribution
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [dynamodb]
tier: highload
maturity: theory-only
evidence: []
related:
  - A58
---
# DynamoDB Hot Keys and Write Distribution

## Scope

[N02 · Technology and Operations Reading Map](../../navigation/N02-reading-map.md)

- [A58 · Sharding and Partitioning](../../A58-sharding-and-partitioning.md)
- [SD03 · Cell-Based Architecture and Failure Isolation](../../system-design/SD03-cell-based-architecture-and-failure-isolation.md)
- [T03 · Cassandra Partition Keys and Clustering Order](../../technologies/T03-cassandra-partition-keys-and-clustering-order.md)

An append-heavy workload concentrates events on one
tenant or day.
Model partition key activity for the base table and
every secondary index before provisioning more
capacity.

## Normative Rules

- The designer must list point lookups and range
  scans with their expected rates.
- The writer must derive a stable bucket from the
  event identity when a retry must reach the same
  item.
- The reader must know the bucket scheme and its
  version.

## Boundary Constraints

A high number of distinct keys does not ensure even
request distribution.
A secondary index keyed only by a popular status can
concentrate writes again.
Inspect each access path separately and include
projected item size in the cost estimate.

## Example

```text
partition key = tenant + day + bucket(event_id)
sort key = timestamp + event_id
reader = merge ordered results from each active bucket
```

For an illustrative 8000 events per second and eight
uniformly used buckets, expect about 1000 events per
bucket per second.
This is a distribution estimate, not a capacity
guarantee.
Measure actual skew and per-item consumption.

### Failure exercise

Replay one dominant tenant with a burst of repeated
keys.
Compare base table and index throttling.
Increase the simulated bucket count and measure the
resulting read fan-out for a full-day listing.

### Recovery and acceptance

Keep separate continuation state for each ordered
query.
Merge only the next required records.
Preserve unseen rows when creating the next cursor
and reject a cursor bound to another tenant.

## Trade-offs

Random suffixes spread writes but complicate direct
retrieval.
Deterministic suffixes allow point reads but cannot
split repeated writes to the same logical item.
A new scheme needs a migration plan for old buckets.

## Verification Signals

- Compare maximum bucket load with the mean, consumed
  capacity and throttle events.
- Verify complete pagination through a bucket change.
- Check that a retried event does not create a second
  logical record.

### Technical reference

[DynamoDB Hot Keys and Write Distribution — source documentation](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/bp-partition-key-design.html)

## Anti-Patterns

- Using a timestamp alone as a busy partition key.
- Distributing base writes evenly while sending every
  open item to one index key.
