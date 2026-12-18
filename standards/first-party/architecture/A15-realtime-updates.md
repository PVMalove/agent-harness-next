---
id: A15
title: Real-Time Updates
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A47]
---
# Real-Time Updates

## Scope

A client subscribes to live state changes.

## Normative Rules

1. Authenticate each subscription.
2. Include an entity ID and revision in every notification and support snapshot recovery.

## Boundary Constraints

A socket delivers hints. The owning service remains authoritative for state and access.

## Example

```json
{"type":"stock_changed","sku":"blue-7","revision":13}
```

## Trade-offs

Small notifications save bandwidth but require a read after a gap.

## Verification Signals

Reconnect after missing revision 12 and receiving 13 twice. Recover one current view.

## Anti-Patterns

Assuming every connected client sees every update exactly once.
