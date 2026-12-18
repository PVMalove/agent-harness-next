---
id: T01
title: Redis Sorted Sets for Bounded Ordered Indexes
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
  - A66
---
# Redis Sorted Sets for Bounded Ordered Indexes

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [T02 · Redis Lua for Atomic Conditional Updates](T02-redis-lua-for-atomic-conditional-updates.md)
- [A50 · Cache Invalidation](../A50-cache-invalidation.md)

Use a sorted set as a disposable ordered index when
readers need a small recent range per owner.
Persist the authoritative record and revision
elsewhere.
Size the structure from the number of active owners and
retained members.

See [A66 · Keyset Pagination and Batching](../A66-keyset-pagination-and-batching.md).

## Normative Rules

- The writer must use a stable member encoding and a
  score with documented precision.
- Every update must guard against a stale revision.
- Readers must enforce visibility after loading the
  indexed IDs.
- Trim the set to its declared capacity without racing
  a newer write.

## Boundary Constraints

Scores are double precision.
Millisecond timestamps fit within the exact integer
range at present.
An arbitrary 64-bit ID may lose precision when used as
a score.
For equal scores Redis compares member bytes.
Encode numeric tie breakers at fixed width when numeric
ordering matters.

## Example

```text
ZADD recent:{42} 1730000000123 0000000000000007
ZADD recent:{42} 1730000000123 0000000000000008
ZRANGE recent:{42} 0 19 REV WITHSCORES
ZREMRANGEBYRANK recent:{42} 0 -1001
```

The final command retains at most the newest thousand
members.
Run insertion and trimming in a bounded script when the
cap must hold atomically.
Keep a revision guard for deletes so that late arrivals
cannot resurrect removed entries.

### Implementation details

For deep pagination with timestamp ties, use an
equal-score lexicographic index with a composite
timestamp and ID member or switch to an authoritative
keyset query.
A score-only exclusive cursor can lose members at the
boundary.

### Recovery procedure

Build a new generation from a source watermark, apply
changes after that point and switch the reader only
after catching up.
Retain the old generation for a bounded rollback
interval.
Limit background rebuilds per shard.

## Trade-offs

A single hot set concentrates writes on one shard.
Bucketing by time spreads state and bounds rebuilds but
requires merging multiple sorted ranges.
Keep the number of buckets consulted per page explicit.

## Verification Signals

- Check tie ordering, duplicate adds, stale removes and
  the maximum cardinality.
- Measure memory per populated owner and p99 command
  latency at peak trim frequency.
- Compare paginated IDs with a sorted source snapshot.

### Technical reference

[Redis Sorted Sets for Bounded Ordered Indexes — source documentation](https://redis.io/docs/latest/commands/zadd/)

## Anti-Patterns

- Casting an entire 64-bit sequence to a floating
  score.
- Using a moving rank offset as a durable cursor during
  concurrent writes.
