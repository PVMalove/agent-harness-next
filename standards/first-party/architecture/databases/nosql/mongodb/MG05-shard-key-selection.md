---
id: MG05
title: MongoDB Shard Key Selection
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mongodb]
tier: production
maturity: theory-only
evidence: []
related: [A58, MG01]
---
# MongoDB Shard Key Selection

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Select a shard key for skewed
MongoDB tenants and mixed routing
patterns.

### Related mechanisms

- [A58 · Sharding and Partitioning](../../../A58-sharding-and-partitioning.md)
- [MG01 · MongoDB Compound Index Key Order](MG01-mongodb-compound-index-key-order.md)

## Normative Rules

- Measure cardinality, frequency
  and monotonicity.
- Include high-volume tenants in
  samples.
- Evaluate targeted reads and write
  distribution together.

## Boundary Constraints

Hashing distributes different input
values.

Repeated writes to one identical
shard key still target the same
range.

## Example

```text
db.events.createIndex({ tenant: 1, eventId: "hashed" })
db.events.find({ tenant: 7, eventId: 91 }).explain("executionStats")
```

Compare tenant-only routing with a
compound candidate on separate
sharded fixtures.

Include point reads and the newest
hundred events for each tenant.

### Decision table

| Observation | Action |
| --- | --- |
| One tenant dominates writes | Test a compound key |
| Tenant range queries scatter | Measure the extra merge cost |

### Operational response

Inspect shard targeting and
per-shard write rates.

Distinguish an active migration
from persistent key skew before
planning resharding.

## Trade-offs

More entropy can spread writes
while increasing the number of
shards touched by chronological
scans.

## Verification Signals

Replay the busiest tenant and a
uniform sample.

Measure the hottest shard and query
fan-out after balancing.

### Technical reference

[MongoDB Shard Key Selection — www.mongodb.com](https://www.mongodb.com/docs/manual/core/sharding-choose-a-shard-key/)

## Anti-Patterns

Judging a key by distinct count
alone.
