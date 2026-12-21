---
id: RC05
title: Redis Sentinel Failover and Client Recovery
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [redis]
tier: production
maturity: theory-only
evidence: []
related: [RC04, RC06]
---
# Redis Sentinel Failover and Client Recovery

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Reconnect a non-clustered Redis client after
Sentinel promotes a replica.

### Related mechanisms

- [RC04 · Redis Cluster Slots and Redirections](RC04-cluster-slots-and-redirections.md)
- [RC06 · Redis AOF Rewrite and Durability](RC06-aof-rewrite-and-durability.md)

## Normative Rules

- Configure multiple Sentinel endpoints and the
  monitored service name.
- Discover the primary on reconnect.
- Retire pooled connections to the former
  primary.

## Boundary Constraints

Sentinel quorum establishes objective failure.

Authorization for failover also needs a majority
of Sentinels.

Asynchronous replication can lose recent writes.

## Example

```text
SENTINEL get-master-addr-by-name cache-main
SENTINEL ckquorum cache-main
```

Run the commands on Sentinel.

In a three-Sentinel lab isolate the primary and
observe promotion.

Query ROLE on the newly discovered Redis
endpoint before resuming writes.

### Decision table

| Observation | Action |
| --- | --- |
| Primary address changed | Rebuild pooled connections |
| Sentinels lack a majority | Restore quorum before relying on failover |

### Operational response

Compare Sentinel views and discard stale
sockets.

Rebuild disposable cache entries from the
origin.

Reconcile uncertain operations through
authoritative receipts.

## Trade-offs

Short detection intervals reduce interruption
but make transient network pauses more
disruptive.

## Verification Signals

Measure time to the first successful write
through the application pool.

Verify the old endpoint stops receiving new
traffic.

### Technical reference

[Redis Sentinel Failover and Client Recovery — redis.io](https://redis.io/docs/latest/operate/oss_and_stack/management/sentinel/)

## Anti-Patterns

Hardcoding the first discovered address as the
permanent writer.
