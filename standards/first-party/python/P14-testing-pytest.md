---
id: P14
title: Python — Service Tests with pytest
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P14.py.txt
    kind: code
implements: [A17]
related: [C06]
---
# Python — Service Tests with pytest

## Scope

A pytest suite covers a service change.

## Implementation Rules

1. Use function-scoped mutable fixtures.
2. Separate pure rules, real adapter tests and a small end-to-end suite.
3. Test structural boundaries through imports.

## Good Example

[View Python example for P14](references/P14.py.txt)

## Anti-Pattern

Using shared mutable fixtures that require tests to run in creation order.

## Verification

Run the suite twice in different orders. Add a forbidden import in a fixture and verify the diagnostic names the file.
