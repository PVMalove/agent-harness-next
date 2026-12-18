---
id: RC03
title: Redis Streams XAUTOCLAIM Recovery
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [redis]
tier: production
maturity: theory-only
evidence: []
related: [A22, BR03, RC01]
---
# Redis Streams XAUTOCLAIM Recovery

## Scope

Recover pending stream messages from consumers that
stopped before acknowledgement.
Choose a minimum idle interval using the longest
supported handling time and expected pauses.

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

### Related mechanisms

- [A22 · Redis Caches and Streams](../../A22-cache-and-streams-redis.md)
- [BR03 · NATS JetStream Pull Consumers and Redelivery](../../brokers/BR03-nats-jetstream-pull-consumers-and-redelivery.md)
- [RC01 · Redis Expiration and Conditional TTL Updates](RC01-redis-expiration-and-conditional-ttl-updates.md)

## Normative Rules

- Give every worker a distinct consumer identity.
- Inspect the group pending entries before claiming
  work.
- Bound each recovery pass.
- Persist the business effect and its deduplication
  identity before acknowledging a recovered entry.

## Boundary Constraints

An idle entry can belong to a slow live worker.
A claim transfers pending ownership but does not cancel
the original process.
Acknowledgement applies to the group and message ID.
The destination must protect concurrent attempts.

## Example

```text
XPENDING jobs workers
XAUTOCLAIM jobs workers recovery-2 60000 0-0 COUNT 20
XPENDING jobs workers - + 10
XACK jobs workers 1730000000000-0
```

The idle value uses milliseconds.
Replace the last ID with one actually returned and
acknowledge only after durable processing.
Feed the returned next cursor into the next claim call.
A zero cursor ends this scan but other entries can
become eligible later.

### Diagnostics

Check idle time and delivery count for entries
repeatedly returned.
Distinguish unavailable payloads from handler
exceptions.
On versions returning deleted IDs separately, record
them as a retention or reconciliation incident.
Inspect trimming against the recovery horizon.

### Operational response

Limit retries for permanently invalid data.
Persist a review record and its original identity before
removing the pending entry under an explicit policy.
Repeat the scan after a delay to collect newly idle
work.

## Trade-offs

Short idle limits recover quickly but duplicate slow
work.
Long limits reduce overlap while delaying abandoned
tasks.
Excessive recovery traffic can starve new deliveries.

## Verification Signals

- Terminate a worker after a commit and before XACK.
- Reclaim the entry and confirm a single effect.
- Exercise a late original worker, a trimmed record and
  repeated scans with no eligible entries.

### Reference

[Redis Streams XAUTOCLAIM Recovery — technical documentation](https://redis.io/docs/latest/commands/xautoclaim/)

## Anti-Patterns

- Using stream length to estimate the pending backlog.
- Assuming that successful claim establishes exclusive
  access to an external resource.
