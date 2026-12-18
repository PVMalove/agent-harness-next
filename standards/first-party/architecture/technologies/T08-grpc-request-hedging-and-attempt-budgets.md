---
id: T08
title: gRPC Request Hedging and Attempt Budgets
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [grpc]
tier: highload
maturity: theory-only
evidence: []
related:
  - A45
---
# gRPC Request Hedging and Attempt Budgets

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [SD02 · Cascading Failure and Retry Amplification](../system-design/SD02-cascading-failure-and-retry-amplification.md)
- [T10 · Envoy Upstream Circuit Breaking and Pool Limits](T10-envoy-upstream-circuit-breaking-and-pool-limits.md)

Consider hedged RPCs for replay-safe reads whose tail
latency is dominated by occasional slow backends.
Verify support in the actual client library and load
balancer before configuring a service policy.

See [A45 · Resilience Patterns](../A45-resilience-patterns.md).

## Normative Rules

- The client must limit concurrent copies and enforce
  one deadline across the original call and every
  hedge.
- Admit extra work only with measured spare capacity.
- Restrict the policy to explicit methods and classify
  which statuses may allow another attempt.

## Boundary Constraints

A hedge starts before an earlier attempt finishes.
A retry normally follows an observed failure.
Combining a proxy retry loop with client hedging can
multiply load.
Cancellation cannot reverse completed effects or
guarantee the server stops immediately.

## Example

```json
{"methodConfig":[{
 "name":[{"service":"catalog.Reader","method":"Get"}],
 "hedgingPolicy":{"maxAttempts":2,"hedgingDelay":"0.075s",
 "nonFatalStatusCodes":["UNAVAILABLE"]}
}]}
```

The policy allows two total attempts.
In a supporting implementation, the second may start
after 75 milliseconds if the first is still pending.
A nonfatal response can accelerate a later attempt.
Set the overall deadline at call creation and check
the resolved service configuration.

### Implementation details

Measure latency at fixed offered load.
If ten percent of original calls cross the hedge
delay, up to roughly ten additional attempts per
hundred calls can start from that timer alone.
Include early nonfatal responses in measured
amplification.

### Recovery procedure

Route attempts to independent healthy capacity when
supported.
Stop hedging during saturation and compare with a
control using no extra attempts.
Verify that losing handlers observe cancellation and
release outstanding database operations.

## Trade-offs

Hedging can lower tail latency when delays are
independent.
Correlated queueing sends redundant work to the same
bottleneck.
A higher delay reduces extra work but saves less time
for slow calls.

## Verification Signals

- Count original requests, attempts, cancellations,
  extra CPU and completed work after the caller
  deadline.
- Compare p99 and goodput with a slow replica and a
  saturated cluster.
- Confirm that the client actually applied the policy.

### Technical reference

[gRPC Request Hedging and Attempt Budgets — source documentation](https://grpc.io/docs/guides/request-hedging/)

## Anti-Patterns

- Enabling hedges for every RPC including
  non-idempotent writes.
- Reporting a lower client percentile without
  accounting for additional server occupancy.
