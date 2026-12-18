---
id: CA02
title: Client-Side Cache Invalidation and Reconnection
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
  - A50
---
# Client-Side Cache Invalidation and Reconnection

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [CA01 · Redis Eviction and Origin Capacity](CA01-redis-eviction-and-origin-capacity.md)
- [T02 · Redis Lua for Atomic Conditional Updates](../technologies/T02-redis-lua-for-atomic-conditional-updates.md)

Processes keep local copies of frequently read Redis
values.
Define how a reader notices changes when an
invalidation arrives before a response or the tracking
connection disconnects.

See [A50 · Cache Invalidation](../A50-cache-invalidation.md).

## Normative Rules

- The client must scope entries by representation and
  permission boundary.
- It must register an in-flight read before issuing the
  fetch.
- Invalidation must remove cached data and invalidate
  older pending fills.
- On tracking loss the client must discard affected
  entries before trusting the local cache again.

## Boundary Constraints

A process-local cache does not share eviction or expiry
state with other replicas.
Redis tracking concerns changes known to Redis.
A database update that never updates or invalidates
Redis still needs a durable propagation path.
Keep a maximum local age within the business freshness
budget.

## Example

```text
read K starts at local generation 12
invalidation for K advances generation to 13
delayed response returns the value from generation 12
publish only if captured generation equals current generation
```

Perform the generation check and local insertion under
the same synchronization boundary.
On disconnect advance a connection epoch as well.
An outstanding result from the previous epoch cannot
repopulate the new cache even if the per-key counter
restarts.

### Failure exercise

Use two processes and separate data and invalidation
connections.
Delay the response to a read, update the key from the
other process and deliver the invalidation first.
Repeat with a tracking disconnect during the update.

### Recovery and acceptance

Flush affected data and cancel stale fills.
Reestablish tracking before repopulation.
Cap concurrent refills across local workers and measure
Redis load when many clients reconnect together.
Use a fresh authoritative read for strict operations.

## Trade-offs

Local hits reduce network work but multiply memory by
process count.
Broadcast invalidation can reduce server tracking state
while increasing client traffic.
High write rates can eliminate most benefits.

## Verification Signals

- Count local hits, invalidations, discarded late
  responses and reconnect flushes.
- Compare visible versions across processes after the
  race.
- Check memory use for pending keys that never receive
  a normal response.

### Technical reference

[Client-Side Cache Invalidation and Reconnection — source documentation](https://redis.io/docs/latest/develop/reference/client-side-caching/)

## Anti-Patterns

- Reconnecting the invalidation subscription while
  serving old entries.
- Clearing a dictionary but allowing callbacks from the
  old connection to refill it.
