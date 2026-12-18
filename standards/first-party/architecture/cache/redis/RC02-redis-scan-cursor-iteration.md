---
id: RC02
title: Redis SCAN Cursor Iteration
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [redis]
tier: production
maturity: theory-only
evidence: []
related: [CA01, RC01, T12]
---
# Redis SCAN Cursor Iteration

## Scope

Enumerate keys for bounded maintenance or diagnostics while
foreground traffic continues.
Use incremental iteration when the keyspace cannot be retrieved
safely in one blocking operation.

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

### Related mechanisms

- [CA01 · Redis Eviction and Origin Capacity](../CA01-redis-eviction-and-origin-capacity.md)
- [RC01 · Redis Expiration and Conditional TTL Updates](RC01-redis-expiration-and-conditional-ttl-updates.md)
- [T12 · Bloom Filter Sizing and Safe Negative Lookups](../../technologies/T12-bloom-filter-sizing-and-safe-negative-lookups.md)

## Normative Rules

- Start at cursor zero and pass each returned cursor unchanged to the
  next call.
- Stop only when the returned cursor is zero.
- Make processing idempotent and limit queued follow-up commands by
  memory and latency budget.

## Boundary Constraints

COUNT is a work hint.
A call can return no matching keys and a nonzero cursor.
A complete iteration can return duplicates.
Keys added or removed during the pass do not have snapshot semantics.
MATCH limits returned results without necessarily limiting traversal
work.

## Example

```text
SCAN 0 MATCH view:v2:* COUNT 100
example reply = cursor 736 and an empty array
SCAN 736 MATCH view:v2:* COUNT 100
example reply = cursor 0 and two keys
process the final keys before stopping
```

The cursor values are illustrative.
Treat them as opaque strings and retain the node identity for
cluster-aware iteration.
Confirm whether the client scans one node or coordinates primaries.
Keep independent progress per node when implementing that
coordination.

### Diagnostics

Record call duration, matched keys, scanned batches and downstream
queue depth.
Reduce work per call when server latency rises.
Compare the rate of change with traversal time because an unbounded
growing keyspace can prevent useful completion.

### Operational response

After a topology change repeat affected node scans and tolerate
duplicates.
Before mutating a returned key verify its current generation
atomically.
A matching name recorded earlier may now refer to fresh data.

## Trade-offs

Small batches reduce individual stalls but increase network calls.
Larger batches improve throughput while competing with application
commands.
Exact inventories require an independent consistent snapshot or a
maintained index.

## Verification Signals

- Include an empty intermediate page, repeated keys and concurrent
  replacement in the test harness.
- Verify the last page is processed.
- Confirm an interrupted pass can restart without repeating an
  irreversible action.

### Reference

[Redis SCAN Cursor Iteration — technical documentation](https://redis.io/docs/latest/commands/scan/)

## Anti-Patterns

- Stopping at the first empty result.
- Running KEYS against an unbounded live namespace or treating a
  cursor as a durable global offset.
