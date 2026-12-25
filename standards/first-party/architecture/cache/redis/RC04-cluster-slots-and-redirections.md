---
id: RC04
title: Redis Cluster Slots and Redirections
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [redis]
tier: production
maturity: theory-only
evidence: []
related: [RC05, T02]
---
# Redis Cluster Slots and Redirections

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Keep related Redis keys together and
handle redirection during slot
migration.

### Related mechanisms

- [RC05 · Redis Sentinel Failover and Client Recovery](RC05-sentinel-failover-and-client-recovery.md)
- [T02 · Redis Lua for Atomic Conditional Updates](../../technologies/T02-redis-lua-for-atomic-conditional-updates.md)

## Normative Rules

- Use a cluster-aware client.
- Place only keys that require one
  atomic operation under a common hash
  tag.
- Bound redirection attempts by the
  caller deadline.

## Boundary Constraints

MOVED updates routing knowledge.

ASK directs a temporary retry to
another node and requires ASKING on
that connection before the command.

## Example

```text
CLUSTER KEYSLOT quota:{42}:balance
CLUSTER KEYSLOT quota:{42}:receipt
```

Compare both slot numbers.

Migrate that slot in a lab while
replaying requests with an operation
ID.

Observe temporary redirection before
the ownership change completes.

### Decision table

| Observation | Action |
| --- | --- |
| MOVED reply | Refresh cluster routing |
| ASK reply | Retry once with ASKING on the target |

### Operational response

Refresh the slot map after persistent
MOVED replies.

Treat an unknown result after a
connection drop separately from a
routing error.

## Trade-offs

Co-location enables multi-key scripts
but concentrates traffic for a hot
tenant on one shard.

## Verification Signals

Verify one debit per operation during
migration.

Check that unrelated tenants remain
distributed across slots.

### Technical reference

[Redis Cluster Slots and Redirections — redis.io](https://redis.io/docs/latest/operate/oss_and_stack/reference/cluster-spec/)

## Anti-Patterns

Treating ASK as permanent ownership or
placing every tenant under one tag.
