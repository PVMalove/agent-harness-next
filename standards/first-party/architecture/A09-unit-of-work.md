---
id: A09
title: Unit of Work
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A09.py.txt
    kind: code
related: [A10]
---
# Unit of Work

## Scope

A command updates several records in one store.

## Normative Rules

1. Open one unit of work per attempt.
2. Give the handler one commit point and roll back uncommitted work on exit.

## Boundary Constraints

Keep network calls outside the transaction. Stage durable delivery intent inside it.

## Example

[View Python example for A09](references/A09.py.txt)

## Trade-offs

Short transactions reduce lock time but require a separate delivery step.

## Verification Signals

Fail after the first write. A fresh connection must see neither change.

## Anti-Patterns

Committing inside each repository method.
