---
id: P18
title: Python — Redis Streams with redis-py
audience: [developer, code-review]
languages: [python]
technologies: [redis]
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P18.py.txt
    kind: code
implements: [A22]
related: [C06]
---
# Python — Redis Streams with redis-py

## Scope

An asyncio worker reads Redis Streams.

## Implementation Rules

1. Use a shared redis.asyncio pool and a named consumer group.
2. Process pending entries after failure and acknowledge only durable results.
3. Use Pub/Sub for lossy signals.

## Good Example

[View Python example for P18](references/P18.py.txt)

## Anti-Pattern

Reading only new IDs forever and leaving failed deliveries pending.

## Verification

Stop after persistence and reclaim with XAUTOCLAIM. Verify one effect and inspect persistence and eviction settings in redis.conf.
