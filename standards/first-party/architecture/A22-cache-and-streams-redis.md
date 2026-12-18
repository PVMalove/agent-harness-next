---
id: A22
title: Redis Caches and Streams
audience: [architect, code-review]
languages: [any]
technologies: [redis]
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A53]
---
# Redis Caches and Streams

## Scope

Redis carries temporary state, jobs or notifications.

## Normative Rules

1. Use Streams with pending recovery for local jobs.
2. Use Pub/Sub only for disposable hints and expire dialogue state.

## Boundary Constraints

Keep durable business facts in the owning database. A cache miss cannot grant access.

## Example

```redis
XGROUP CREATE jobs workers 0 MKSTREAM
XREADGROUP GROUP workers w1 COUNT 10 STREAMS jobs >
# After the durable effect, acknowledge the delivered ID.
XACK jobs workers 1710000000000-0
```

## Trade-offs

Stream retention enables recovery but consumes memory until entries are safe to trim.

## Verification Signals

Stop a consumer before acknowledgement and reclaim its pending entry. Verify one effect.

## Anti-Patterns

Using Pub/Sub as the only record of a payment.
