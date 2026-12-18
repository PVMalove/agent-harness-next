---
id: A54
title: Circuit Breaker
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A45]
---
# Circuit Breaker

## Scope

Repeated failures consume the caller’s remaining capacity.

## Normative Rules

1. Count eligible failures while closed.
2. Open at the configured threshold and admit a bounded probe after cooldown.

## Boundary Constraints

Isolate state per dependency. Exclude caller cancellation and business rejection from outage counts.

## Example

```text
closed --failure threshold--> open
open --cooldown--> half-open
half-open --probe succeeds--> closed
half-open --probe fails--> open
```

## Trade-offs

A long cooldown reduces pressure but delays detection of recovery.

## Verification Signals

Advance a fake clock through open and half-open states. Fail a probe to reopen and pass the next to close.

## Anti-Patterns

Letting every waiting caller probe at once.
