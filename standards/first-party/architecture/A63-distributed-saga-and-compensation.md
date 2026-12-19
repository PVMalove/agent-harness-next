---
id: A63
title: Distributed Saga and Compensation
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A12
---
# Distributed Saga and Compensation

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A12 · Messaging and Workflow](A12-messaging-and-workflow.md)

Checkout spans independent inventory, payment and order stores.

## Normative Rules

1. Model checkout as explicit durable phases.
2. Track reservation, authorization, allocation and capture by
   correlation ID and operation version.
3. Identify the irreversible action before writing cancellation logic.

## Boundary Constraints

Before capture, release reserved inventory and void an authorization
when required.
During uncertain capture, reconcile with the provider before deciding
to compensate.
Ignore obsolete timeout generations and ensure late successful effects
have an owner.

## Example

```text
reserve stock -> authorize payment -> capture -> fulfill
authorization denied -> release reservation by ID and version
capture unknown -> reconcile by capture ID before compensation
```

### Uncertain capture

#### Arrange

Persist the authorization and allocation identifiers.
Simulate a payment capture whose successful response never reaches the
coordinator.

#### Exercise the boundary

Deliver a timeout and a delayed confirmation.
Query the provider using the original operation identity before
issuing a reversal.

#### Inspect the outcome

Correlate every compensation with the step version it reverses.
A stale timeout cannot release allocated goods after confirmed
capture.

### S51 · C# — MassTransit Sagas with EF Core

Correlate saga messages by operation identity and persist state
transitions with concurrency protection.
Track reservation, authorization, allocation and capture separately.
Reconcile unknown outcomes before issuing compensation.

### A12 · Messaging and Workflow

When checkout depends on replies, persist the expected phase before
issuing the next command.
Save timeouts with a generation number so obsolete timers cannot
cancel a later phase.

Delay an authorization until after compensation.
Verify the owner reconciles the late result instead of issuing a
second capture.

## Trade-offs

Local commits avoid distributed locks but users may see a pending
outcome.

## Verification Signals

Replay each transition twice.
Deliver a timeout during capture and then a late success.
Verify one terminal result and no incompatible refund or release.

[Catalog evidence, A63](https://github.com/PVMalove/agent-harness-next/issues/834)
Trace a failed checkout through the compensation transition and its final state.

## Anti-Patterns

Compensating a newer reservation with an old timeout.
