---
id: A70
title: Legacy Migration with a Strangler Facade and Shadow Reads
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: theory-only
evidence: []
related: [A01]
---
# Legacy Migration with a Strangler Facade and Shadow Reads

## Scope

A legacy capability must move without a single cutover.

This design has no verified implementation in the reference set. Test it before adoption.

## Normative Rules

1. Route a bounded cohort through a strangler facade.
2. Run the candidate in shadow mode and compare normalized responses before promotion.

## Boundary Constraints

Keep one authoritative writer. Block external effects from shadow traffic and redact mirrored data.

## Example

[View Python example for A70](references/A70.py.txt)

## Trade-offs

Parallel execution increases capacity needs but exposes contract differences early.

## Verification Signals

Replay a purchase with a divergent result. Record the difference and verify one charge and immediate route rollback.

## Anti-Patterns

Letting both implementations send customer notifications.
