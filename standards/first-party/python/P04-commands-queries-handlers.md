---
id: P04
title: Python — Commands, Queries and Handlers
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P04.py.txt
    kind: code
implements: [A05]
related: [C06]
---
# Python — Commands, Queries and Handlers

## Scope

An API translates a request into a local operation.

## Implementation Rules

1. Use immutable command and query inputs.
2. Map DTOs at entry and inject the specific handler.
3. Keep queries free of writes.

## Good Example

[View Python example for P04](references/P04.py.txt)

## Anti-Pattern

Passing a FastAPI Request into the handler and dispatching on its method.

## Verification

Call the handler directly with Reserve. Execute the query twice under read-only permissions.
