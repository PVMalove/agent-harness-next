---
id: P03
title: Python — Result Type
audience: [developer, code-review]
languages: [python]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P03.py.txt
    kind: code
implements: [A06]
related: [C06]
---
# Python — Result Type

## Scope

A use case can return an expected rejection.

## Implementation Rules

1. Use a typed Result with mutually exclusive success and error variants.
2. Match both branches and propagate infrastructure exceptions separately.

## Good Example

[View Python example for P03](references/P03.py.txt)

## Anti-Pattern

Using None for both a missing order and a timed-out query.

## Verification

Match Ok(0) and Error("order_missing"). Confirm a connection timeout escapes the result mapper.
