---
id: P20
title: Python — Input Validation with Pydantic
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P20.py.txt
    kind: code
implements: [A28, A07]
related: [C06]
---
# Python — Input Validation with Pydantic

## Scope

Pydantic v2 validates external input.

## Implementation Rules

1. Forbid unexpected fields on commands and set strict numeric constraints.
2. Convert the DTO to a plain application input and map validation details at the edge.

## Good Example

[View Python example for P20](references/P20.py.txt)

## Anti-Pattern

Reusing an input DTO as a response and exposing write-only fields.

## Verification

Reject true, zero and an unknown admin field. Check a valid integer maps to Buy and the error envelope excludes raw sensitive input.
