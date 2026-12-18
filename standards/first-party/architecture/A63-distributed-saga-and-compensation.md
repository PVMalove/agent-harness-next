---
id: A63
title: Distributed Saga and Compensation
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A12]
---
# Distributed Saga and Compensation

## Scope

Checkout spans independent inventory, payment and order stores.

## Normative Rules

1. Persist each phase, timeout and correlation ID.
2. Reserve resources, execute the pivot and complete the remaining steps with safe retries.

## Boundary Constraints

Before the pivot, use versioned compensation. After an irreversible capture, reconcile or issue a distinct refund.

## Example

```text
reserve stock -> authorize payment -> capture -> fulfill
authorization denied -> release reservation by ID and version
capture unknown -> reconcile by capture ID before compensation
```

## Trade-offs

Local commits avoid distributed locks but users may see a pending outcome.

## Verification Signals

Delay payment confirmation past a timeout and deliver it twice. Verify one terminal outcome and no leaked hold.

## Anti-Patterns

Compensating a newer reservation with an old timeout.
