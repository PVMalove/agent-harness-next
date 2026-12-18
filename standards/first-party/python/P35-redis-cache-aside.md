---
id: P35
title: Python — Cache-Aside with Redis
audience: [developer, code-review]
languages: [python]
technologies: [redis]
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P35.py.txt
    kind: code
implements: [A39, A50]
related: [C06]
---
# Python — Cache-Aside with Redis

## Scope

A read port caches a Redis response.

## Implementation Rules

1. Canonicalize tenant, filters and schema version before hashing.
2. Set ex on every write and bound concurrent origin reads on cache failure.
3. Never cache authorization decisions here.

## Good Example

[View Python example for P35](references/P35.py.txt)

## Anti-Pattern

Using a process-random hash or omitting the tenant from the cache key.

## Verification

Swap filter field order, change tenant and expire the key. Expect reuse, isolation and one fresh load respectively.
