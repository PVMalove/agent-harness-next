---
id: T02
title: Redis Lua for Atomic Conditional Updates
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
  - A56
---
# Redis Lua for Atomic Conditional Updates

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [T01 · Redis Sorted Sets for Bounded Ordered Indexes](T01-redis-sorted-sets-for-bounded-ordered-indexes.md)
- [CA02 · Client-Side Cache Invalidation and Reconnection](../cache/CA02-client-side-cache-invalidation-and-reconnection.md)

Use a short server-side script when a conditional change
must inspect several keys in one cluster slot.
Define whether the result is disposable coordination state
or a business fact that needs a durable transaction
elsewhere.

See [A56 · Cache Stampede Protection](../A56-cache-stampede-protection.md).

## Normative Rules

- The caller must supply every key explicitly and use a
  shared hash tag.
- Validate arguments, key types and bounds before the first
  mutation.
- The script must have a bounded execution cost.
- The caller must handle a lost response without blindly
  repeating a decrement.

## Boundary Constraints

Atomic execution prevents interleaving on the server.
It does not roll back earlier writes after a runtime error.
Replication and failover can change what survives.
Keep authoritative balances in a store that meets the
required durability contract.

## Example

```lua
local n = tonumber(ARGV[1])
local left = tonumber(redis.call('GET', KEYS[1]))
if not n or n < 1 or n % 1 ~= 0 then return -1 end
if not left or left < n then return 0 end
redis.call('DECRBY', KEYS[1], ARGV[1])
return 1
```

This fragment admits a positive integer against a bounded
quota.
Require canonical decimal input and a small safe range at
the client.
The single key holds an expiring integer.
A missing or insufficient quota denies admission.
The fragment alone does not deduplicate retries.

### Implementation details

For replay-sensitive operations use a second key containing
the operation ID and original outcome.
Check it before decrementing.
Bind the ID to the requested amount and keep both keys in
the same slot.
Choose a retention window longer than the retry interval.

### Recovery procedure

Load the script by digest and handle NOSCRIPT by loading
the reviewed body again.
An explicit missing-script response is different from a
network timeout after execution.
Reconcile ambiguous results before any repeat.

## Trade-offs

One round trip reduces coordination overhead.
Long loops block unrelated commands on the same server.
Keep large scans, network I/O and unbounded cleanup outside
the script.

## Verification Signals

- Drive concurrent callers against a known quota and count
  approvals.
- Test missing keys, invalid amounts, reply loss and a
  script cache flush.
- Record server latency during the busiest execution
  interval.

### Technical reference

[Redis Lua for Atomic Conditional Updates — source documentation](https://redis.io/docs/latest/develop/programmability/eval-intro/)

## Anti-Patterns

- Calling a decrement twice after a timeout.
- Treating a runtime error as a transaction rollback or
  looping over an unbounded list in Lua.
