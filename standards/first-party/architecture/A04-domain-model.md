---
id: A04
title: Domain Model
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A04.py.txt
    kind: code
related: [A09]
---
# Domain Model

## Scope

Several values must change together to preserve a business rule.

## Normative Rules

1. Choose an aggregate root.
2. Validate changes before mutation and record events only for accepted changes.

## Boundary Constraints

Creation checks new business policy. Reconstitution restores valid stored state without issuing a second creation event.

## Example

[View Python example for A04](references/A04.py.txt)

## Trade-offs

Large aggregates simplify checks but increase write conflicts.

## Verification Signals

Restore a paid order and try to pay it again. Check state and pending events.

## Anti-Patterns

Letting callers edit the order total separately from its lines.
