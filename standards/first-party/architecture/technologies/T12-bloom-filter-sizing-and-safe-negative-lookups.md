---
id: T12
title: Bloom Filter Sizing and Safe Negative Lookups
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [redis]
tier: highload
maturity: theory-only
evidence: []
related:
  - A39
---
# Bloom Filter Sizing and Safe Negative Lookups

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A39 · Caching Strategy](../A39-caching-strategy.md)
- [A50 · Cache Invalidation](../A50-cache-invalidation.md)
- [CA01 · Redis Eviction and Origin Capacity](../cache/CA01-redis-eviction-and-origin-capacity.md)

Use a Bloom filter to avoid expensive lookups for absent
keys when the application can prove the filter covers
the relevant source generation.
Keep the backing store authoritative.

## Normative Rules

- The designer must choose expected distinct insertions
  and a target false-positive probability.
- Encode keys consistently across producers and readers.
- Treat a positive as a candidate requiring an exact
  lookup.
- Bypass the filter when its generation or update
  coverage is uncertain.

## Boundary Constraints

The theoretical no-false-negative guarantee concerns
correctly inserted items in an intact filter.
It cannot cover an update lost between a database commit
and insertion.
A missing Redis key after eviction is not proof that the
source is empty.
Never use approximate membership as authorization.

## Example

```text
BF.RESERVE members:v3 0.01 1000000
BF.INSERT members:v3 NOCREATE ITEMS tenant7:item42
BF.EXISTS members:v3 tenant7:item42
```

Reserve only during initialization. For live writes use
[BF.INSERT with NOCREATE](https://redis.io/docs/latest/commands/bf.insert/) to detect loss.
[BF.EXISTS](https://redis.io/docs/latest/commands/bf.exists/) alone returns zero for a missing key.
Check key existence, generation readiness and membership atomically.
Use a shared slot for metadata and filter keys in Redis Cluster.
For one million entries and one percent target error,
the ideal bit count is about 9.6 million bits before
implementation overhead.
The optimal hash count rounds to about seven.
Measure actual allocated memory.

### Implementation details

Build a candidate generation from a consistent snapshot.
Record a change position, apply the tail and compare
sampled known positives before publishing it.
During catch-up use an exact lookup for keys that may be
newer than the generation.

### Recovery procedure

If the active filter disappears or falls behind, disable
negative shortcuts.
Bound direct reads to protect the origin while rebuilding.
Standard Bloom filters cannot safely delete an item by
clearing its shared bits.
Rebuild when obsolete entries inflate positives.

| Condition | Choice |
| --- | --- |
| Complete current generation | Use a guarded negative |
| Building or behind | Check the source |
| Missing generation | Disable shortcuts and rebuild |

## Trade-offs

Lower false-positive rates cost memory and hashing work.
A high hit rate for existing keys can make an extra
network round trip more expensive than the reads it
saves.
Test the actual absent-key fraction.

## Verification Signals

- Measure false positives against a known absent
  population and verify all inserted keys return
  positive.
- Delete the test filter during traffic and check that
  existing records remain discoverable.
- Track rebuild duration and exact-store fallback load.

### Technical reference

[Bloom Filter Sizing and Safe Negative Lookups — source documentation](https://redis.io/docs/latest/develop/data-types/probabilistic/bloom-filter/)

## Anti-Patterns

- Returning a definitive absence from an uninitialized
  filter.
- Caching a positive membership answer as a permission
  grant or an existing database row.
