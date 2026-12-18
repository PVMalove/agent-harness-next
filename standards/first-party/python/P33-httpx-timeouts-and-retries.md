---
id: P33
title: Python — HTTPX Timeouts and Retries
audience: [developer, code-review]
languages: [python]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P33.py.txt
    kind: code
implements: [A45]
related: [C06]
---
# Python — HTTPX Timeouts and Retries

## Scope

An HTTPX adapter calls a remote endpoint.

## Implementation Rules

1. Set separate connection, pool, write and read limits under an overall deadline.
2. Retry only safe transient operations with jitter and map RequestError to an adapter outcome.

## Good Example

[View Python example for P33](references/P33.py.txt)

## Anti-Pattern

Repeating a non-idempotent POST after a lost response.

## Verification

Use a mock transport to simulate a connect timeout followed by success and a permanent 422. Confirm two and one attempts respectively.
