---
id: OS02
title: OpenSearch Shard Sizing
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [opensearch]
tier: production
maturity: theory-only
evidence: []
related: [OS01, T05]
---
# OpenSearch Shard Sizing

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Estimate primary shard count from
measured index growth and recovery
time.

### Related mechanisms

- [OS01 · OpenSearch Alias-Based Reindexing](OS01-alias-based-reindexing.md)
- [T05 · OpenSearch Point-in-Time Pagination](../../../technologies/T05-opensearch-point-in-time-pagination.md)

## Normative Rules

- Measure indexed bytes after
  representative ingestion.
- Separate primary data from replica
  copies.
- Include a failed node in the
  placement model.

## Boundary Constraints

An average size hides routing skew.

Query fan-out and per-shard overhead
grow with shard count even if total
bytes stay constant.

## Example

```text
GET /_cat/shards/items_v2?v&bytes=b
GET /_cluster/health/items_v2?level=shards
```

For 240 GiB of primaries and six
balanced shards expect about 40 GiB
each.

One replica doubles stored copies
before operational headroom.

### Decision table

| Observation | Action |
| --- | --- |
| One shard much larger than peers | Investigate routing skew |
| All shards recover too slowly | Evaluate smaller primaries at rollover |

### Operational response

Compare the largest shard with measured
relocation throughput.

Investigate unassigned replicas and
disk watermarks before adding more
shards.

## Trade-offs

Small shards move quickly but increase
scheduling and metadata work.

Large shards can dominate recovery
time.

## Verification Signals

Measure concurrent search latency and
recovery duration while relocating a
fixture shard.

Check distribution after recovery.

### Technical reference

[OpenSearch Shard Sizing — docs.opensearch.org](https://docs.opensearch.org/latest/api-reference/cat/cat-shards/)

## Anti-Patterns

Basing rollover on document count when
document sizes vary widely.
