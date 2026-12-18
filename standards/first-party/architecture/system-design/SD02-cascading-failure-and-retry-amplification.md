---
id: SD02
title: Cascading Failure and Retry Amplification
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: theory-only
evidence: []
related:
  - A45
---
# Cascading Failure and Retry Amplification

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [T08 · gRPC Request Hedging and Attempt Budgets](../technologies/T08-grpc-request-hedging-and-attempt-budgets.md)
- [T10 · Envoy Upstream Circuit Breaking and Pool Limits](../technologies/T10-envoy-upstream-circuit-breaking-and-pool-limits.md)

A dependency slows down while several layers retry
independently.
Prevent recovery traffic from consuming the capacity
required to serve new work and restore the
dependency.

See [A45 · Resilience Patterns](../A45-resilience-patterns.md).

## Normative Rules

- The request owner must propagate an absolute
  deadline or equivalent remaining budget.
- Assign retries to one layer per operation.
- The caller must distinguish an explicit rejection
  from an unknown write outcome.
- Charge additional attempts against a shared,
  expiring budget.

## Boundary Constraints

Count retries by physical downstream attempt.
A timeout does not prove that server work stopped.
Propagate cancellation when supported and measure
work continuing after the client leaves.
Circuit state and retry accounting serve different
purposes.

## Example

```text
client attempts = 3, gateway attempts = 3, adapter attempts = 3
worst case = 3 x 3 x 3 = 27 downstream attempts
100 original operations -> up to 2700 downstream attempts
```

This upper bound assumes every layer retries every
failed call and time permits all attempts.
Measure real amplification as physical calls divided
by original operations for the same dependency and
interval.
Separate normal fan-out from retries.

### Failure exercise

Reduce healthy capacity in a staging pool and delay
responses beyond the attempt timeout.
Observe traffic from existing clients when one
replica returns.
Compare synchronized retries with randomized bounded
backoff and a single retry owner.

### Recovery and acceptance

Suppress optional work and excess retries before
adding traffic to recovering instances.
Admit a small probe population.
Restore normal concurrency only when useful
completions rise and queue age falls.
Reconcile timed-out writes through their original
identity.

## Trade-offs

Aggressive retries can mask brief faults at low load.
Under sustained failure they consume additional
capacity and extend recovery.
A strict budget exposes failures sooner but preserves
resources for other calls.

## Verification Signals

- Measure attempts per operation, remaining deadline
  at dispatch, in-flight work after cancellation and
  time to recover.
- Verify that retryable reads stop on budget
  exhaustion and that unsafe writes do not duplicate
  effects.

### Technical reference

[Cascading Failure and Retry Amplification — source documentation](https://sre.google/sre-book/addressing-cascading-failures/)

## Anti-Patterns

- Resetting the full timeout on every hop.
- Retrying every 503 immediately or releasing an
  entire backlog at the first successful health
  probe.
