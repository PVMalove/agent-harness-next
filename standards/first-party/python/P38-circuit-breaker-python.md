---
id: P38
title: Python — Circuit Breaker
audience: [developer, code-review]
languages: [python]
technologies: []
tier: production
maturity: theory-only
evidence: []
implements: [A54]
related: [C06]
---
# Python — Circuit Breaker

## Scope

A dependency client needs a circuit breaker.

This design has no verified implementation in the reference set. Test it before adoption.

## Implementation Rules

1. Serialize state changes without holding a lock across IO.
2. Use monotonic time and admit one half-open probe.
3. Export state transitions separately from business errors.

## Good Example

[View Python example for P38](references/P38.py.txt)

## Anti-Pattern

Counting a caller cancellation as an outage or leaving a canceled probe permanently active.

## Verification

Under a per-client lock, open after the configured failure threshold. Advance a fake clock and race two admissions. Only one probe may start.
