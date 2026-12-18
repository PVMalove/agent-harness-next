---
id: P09
title: Python — Composition with Dependency Injector
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P09.py.txt
    kind: code
implements: [A13]
related: [C06]
---
# Python — Composition with Dependency Injector

## Scope

A service uses dependency-injector for composition.

## Implementation Rules

1. Keep one declarative container per host.
2. Use Resource for managed pools and Factory for operation objects.
3. Close resources when the host exits.

## Good Example

[View Python example for P09](references/P09.py.txt)

## Anti-Pattern

Binding a singleton handler to a session that closes after the first request.

## Verification

Override the pool provider in a test. Create two handlers, compare lifetimes and verify one shutdown call.
