---
id: S51
title: C# — MassTransit Sagas with EF Core
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S51.cs.txt
    kind: code
implements:
  - A63
  - A12
related:
  - C06
---
# C# — MassTransit Sagas with EF Core

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A63 · Distributed Saga and Compensation](../architecture/A63-distributed-saga-and-compensation.md)
- [A12 · Messaging and Workflow](../architecture/A12-messaging-and-workflow.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S10 · RabbitMQ Messaging](S10-messaging-rabbitmq.md)

A MassTransit saga coordinates checkout through EF Core.

## Implementation Rules

1. Correlate saga messages by operation identity and persist state
   transitions with concurrency protection.
2. Track reservation, authorization, allocation and capture separately.
3. Reconcile unknown outcomes before issuing compensation.

## Good Example

A capture response is lost after allocation.
Query the payment outcome with its original operation key.
Apply a versioned compensation only if the recorded state still permits
reversal.

[View C# example for S51](references/S51.cs.txt)

### Uncertain capture

#### Arrange

Persist the authorization and allocation identifiers.
Simulate a payment capture whose successful response never reaches the
coordinator.

#### Exercise the boundary

Deliver a timeout and a delayed confirmation.
Query the provider using the original operation identity before issuing
a reversal.

#### Inspect the outcome

Correlate every compensation with the step version it reverses.
A stale timeout cannot release allocated goods after confirmed capture.

### A63 · Distributed Saga and Compensation

Before capture, release reserved inventory and void an authorization
when required.
During uncertain capture, reconcile with the provider before deciding to
compensate.
Ignore obsolete timeout generations and ensure late successful effects
have an owner.

Replay each transition twice.
Deliver a timeout during capture and then a late success.
Verify one terminal result and no incompatible refund or release.

### A12 · Messaging and Workflow

When checkout depends on replies, persist the expected phase before
issuing the next command.
Save timeouts with a generation number so obsolete timers cannot cancel
a later phase.

Delay an authorization until after compensation.
Verify the owner reconciles the late result instead of issuing a second
capture.

### Review against A63

Model checkout as explicit durable phases.
Track reservation, authorization, allocation and capture by correlation
ID and operation version.
Identify the irreversible action before writing cancellation logic.

Local commits avoid distributed locks but users may see a pending
outcome.

## Anti-Pattern

Issuing a cancellation for every late timeout without reading the
current state.

## Verification

Deliver an old failure after a later success.
Race a timeout with confirmation and assert one durable transition and
one intended outbound action.
