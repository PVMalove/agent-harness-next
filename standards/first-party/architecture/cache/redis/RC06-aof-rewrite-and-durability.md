---
id: RC06
title: Redis AOF Rewrite and Durability
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [redis]
tier: production
maturity: theory-only
evidence: []
related: [CA01, RC05]
---
# Redis AOF Rewrite and Durability

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Choose Redis append-only persistence
settings under sustained writes.

### Related mechanisms

- [CA01 · Redis Eviction and Origin Capacity](../CA01-redis-eviction-and-origin-capacity.md)
- [RC05 · Redis Sentinel Failover and Client Recovery](RC05-sentinel-failover-and-client-recovery.md)

## Normative Rules

- Record appendfsync policy and storage
  latency.
- Reserve disk and memory for rewrite
  overlap.
- Measure recovery on an isolated copy.

## Boundary Constraints

A rewrite compacts the representation of
current state.

It cannot recover writes that never reached
durable storage.

Replication has a separate failure
boundary.

## Example

```text
CONFIG GET appendfsync
INFO persistence
INFO memory
```

During a scheduled lab rewrite sample
aof_rewrite_in_progress and
aof_last_bgrewrite_status.

Track copy-on-write memory alongside
request latency and available disk.

### Decision table

| Observation | Action |
| --- | --- |
| Rewrite running | Watch copy-on-write memory |
| Last rewrite failed | Check available space and logs |

### Operational response

Investigate delayed fsync and rewrite
failures.

Preserve the complete persistence directory
including the manifest on multi-part
deployments before testing restoration.

## Trade-offs

More frequent synchronization reduces
exposure to loss but increases sensitivity
to storage stalls.

## Verification Signals

Restart a disposable instance from the
copied files.

Compare known markers and recovery duration
with the declared objectives.

### Technical reference

[Redis AOF Rewrite and Durability — redis.io](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/)

## Anti-Patterns

Copying a single incremental file from a
multi-part AOF as a complete backup.
