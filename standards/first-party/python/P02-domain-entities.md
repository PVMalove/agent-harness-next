---
id: P02
title: Python — Domain Entities
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P02.py.txt
    kind: code
implements: [A04]
related: [C06]
---
# Python — Domain Entities

## Scope

An entity owns identity and emits domain events.

## Implementation Rules

1. Use a typed ID for identity and frozen dataclasses for values.
2. Check invariants before recording a change and separate restoration from creation.

## Good Example

[View Python example for P02](references/P02.py.txt)

## Anti-Pattern

Appending a reservation event before checking available stock.

## Verification

Restore stock from a saved count. Check that a rejected reservation leaves both the count and event list unchanged.
