---
id: P16
title: Python — Hexagonal Ports
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P16.py.txt
    kind: code
implements: [A20]
related: [C06]
---
# Python — Hexagonal Ports

## Scope

Application code needs an outbound Python port.

## Implementation Rules

1. Place a minimal Protocol in application/ports.py.
2. Use domain types in its signature and inject the adapter at the host boundary.

## Good Example

[View Python example for P16](references/P16.py.txt)

## Anti-Pattern

Returning an ORM query from a Protocol and requiring the caller to select a session.

## Verification

Run the use case with FixedStock and the real adapter under the same contract. Check application imports exclude SDKs.
