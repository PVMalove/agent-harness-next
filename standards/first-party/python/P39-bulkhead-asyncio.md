---
id: P39
title: Python — Bulkheads with asyncio
audience: [developer, code-review]
languages: [python]
technologies: []
tier: production
maturity: theory-only
evidence: []
implements: [A55]
related: [C06]
---
# Python — Bulkheads with asyncio

## Scope

Async dependencies need independent capacity.

This design has no verified implementation in the reference set. Test it before adoption.

## Implementation Rules

1. Give each dependency its own semaphore, HTTPX pool and database budget.
2. Bound waiting time and queue size and release permits in finally.

## Good Example

[View Python example for P39](references/P39.py.txt)

## Anti-Pattern

Allowing every incoming request to wait indefinitely for one global semaphore.

## Verification

Saturate the search pool and cancel one task. Verify another dependency remains usable and the permit returns.
