---
id: RC01
title: Redis Expiration and Conditional TTL Updates
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [redis]
tier: production
maturity: theory-only
evidence: []
related: [CA01, CA02, RC02]
---
# Redis Expiration and Conditional TTL Updates

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Control the lifetime of derived data without extending an entry
beyond its allowed freshness.
Decide whether the deadline starts at the source revision, cache
insertion or last access.

### Related mechanisms

- [CA01 · Redis Eviction and Origin Capacity](../CA01-redis-eviction-and-origin-capacity.md)
- [CA02 · Client-Side Cache Invalidation and Reconnection](../CA02-client-side-cache-invalidation-and-reconnection.md)
- [RC02 · Redis SCAN Cursor Iteration](RC02-redis-scan-cursor-iteration.md)

## Normative Rules

- Set the initial expiry in the same command as the value.
- Recalculate remaining freshness after a slow fill.
- Use conditional expiration only when its semantics match the
  desired update.
- Check the result of every conditional operation.

## Boundary Constraints

Plain SET replaces an existing value and normally removes its expiry.
KEEPTTL preserves an existing deadline but does not give a new key
one.
In-place changes such as incrementing a counter normally preserve
expiry.
Expiration and early eviction are independent.

## Example

```text
SET view:7 v1 EX 120
TTL view:7
EXPIRE view:7 30 LT
SET view:7 v2 KEEPTTL
TTL view:7
```

Execute the sequence on a disposable key with a server supporting the
LT option.
The shorter deadline applies only if it reduces the remaining
lifetime.
The replacement inherits that deadline.
A TTL of minus one means no expiry and minus two means the key is
absent.

### Diagnostics

Inspect the writer paths for overwrites that omit expiry.
Sample remaining TTL by key family.
Compare it with the source timestamp and maximum age.
Check the effect of a delayed fill after the source value has already
changed.

### Operational response

If a fill has exhausted its freshness window, discard it.
Fix the writer before repairing existing keys.
Apply bounded conditional changes to prevent extending newer values.
Use an atomic version check when the repair depends on the stored
revision.

## Trade-offs

Short lifetimes increase miss traffic.
Jitter can prevent synchronized refills but must remain inside the
allowed age.
Sliding expiry can keep a popular stale entry alive indefinitely.

## Verification Signals

- Test first write, overwrite, conditional shortening, expiration and
  recreation.
- Check time units at every adapter boundary.
- Measure peak origin requests when many keys approach expiry
  together.

### Reference

[Redis Expiration and Conditional TTL Updates — technical documentation](https://redis.io/docs/latest/commands/expire/)

## Anti-Patterns

- Issuing SET and EXPIRE separately with a crash window.
- Assuming a successful value update always preserves the previous
  expiry.
