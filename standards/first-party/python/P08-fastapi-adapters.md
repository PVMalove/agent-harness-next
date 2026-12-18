---
id: P08
title: Python — FastAPI Adapters
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P08.py.txt
    kind: code
implements: [A07]
related: [C06]
---
# Python — FastAPI Adapters

## Scope

FastAPI receives an HTTP request.

## Implementation Rules

1. Validate the transport model before mapping to an operation.
2. Return the documented success envelope and route errors through registered exception handlers.

## Good Example

[View Python example for P08](references/P08.py.txt)

## Anti-Pattern

Returning an exception string from a route as a successful response.

## Verification

Use a fake query to test success and absence. Send invalid path input and assert the handler is never called.
