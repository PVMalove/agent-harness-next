---
id: P25
title: Python — Request Context Middleware
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P25.py.txt
    kind: code
implements: [A30]
related: [C09]
---
# Python — Request Context Middleware

## Scope

An ASGI app serves overlapping requests.

## Implementation Rules

1. Validate or create X-Request-ID and bind it before the first log.
2. Bind actor and trace fields from authenticated and active contexts.
3. Reset tokens even on disconnect.

## Good Example

[View Python example for P25](references/P25.py.txt)

## Anti-Pattern

Logging the same access event from both the middleware and the server with different identifiers.

## Verification

Run two streamed responses and cancel one. Check exactly one access event per request and no context leakage.
